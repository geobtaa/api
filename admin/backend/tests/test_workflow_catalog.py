"""Shared descriptive workflow lookup stays distinct from executable definitions."""

from dataclasses import replace

import pytest
from sqlalchemy import select
from test_sets import BASE, EDITOR, create, headers
from test_sets import api as api

from app.sets.schemas import SetCreate
from app.workflows.catalog import catalog


@pytest.mark.integration
async def test_migrated_catalog_ids_and_shared_references(database_engine):
    async with database_engine.connect() as conn:
        ids = (await conn.scalars(select(catalog.c.workflow_id))).all()
    assert len(ids) == 14
    assert "py_ogm_aardvark" in ids
    assert "py_umedia" not in ids
    assert catalog.name == "workflow_catalog"
    assert "workflow_catalog_id" in SetCreate.model_fields


async def test_catalog_rejects_unknown_value_and_accepts_clear():
    from unittest.mock import AsyncMock

    import pytest

    from app.domain import DomainError
    from app.workflows.catalog import require_catalog

    connection = AsyncMock()
    connection.scalar.return_value = None
    await require_catalog(connection, None)
    connection.scalar.assert_not_called()
    with pytest.raises(DomainError) as error:
        await require_catalog(connection, "py_umedia")
    assert error.value.status == 422
    assert error.value.code == "unknown_workflow"
    connection.scalar.return_value = "py_ogm_aardvark"
    await require_catalog(connection, "py_ogm_aardvark")


@pytest.mark.integration
async def test_catalog_management_and_shared_set_values(api):
    client, actors = api
    url = "/api/v1/admin/workflow-catalog"
    path = url + "/custom"
    entry = {"workflow_id": "custom", "label": "Custom"}
    listing = await client.get(url)
    assert listing.status_code == 200
    manager = replace(EDITOR, permissions=EDITOR.permissions | {"identity:manage"})
    for denied in (
        EDITOR,
        replace(manager, set_ids=frozenset({"maps"})),
        replace(manager, kind="service_account"),
    ):
        actors[0] = denied
        management = await client.get(url + "/management")
        assert management.status_code == 403
        creation = await client.post(url, json=entry, headers=headers())
        assert creation.status_code == 403
        edit = await client.put(path, json={"label": "Change"}, headers=headers())
        assert edit.status_code == 403
        deletion = await client.delete(path, headers=headers())
        assert deletion.status_code == 403

    actors[0] = manager
    missing_headers = await client.post(url, json=entry)
    assert missing_headers.status_code == 422
    for invalid in ({**entry, "workflow_id": ""}, {**entry, "label": "   "}):
        invalid_entry = await client.post(url, json=invalid, headers=headers())
        assert invalid_entry.status_code == 422
    created = await client.post(url, json=entry, headers=headers())
    assert created.status_code == 201
    revision = created.json()["edit_token"]
    assert created.json() == {
        **entry,
        "description": "",
        "acquisition_mode": "",
        "edit_token": revision,
    }
    duplicate = await client.post(url, json=entry, headers=headers())
    assert duplicate.status_code == 409
    invalid_edit = await client.put(path, json=entry, headers=headers())
    assert invalid_edit.status_code == 422

    for set_id in ("maps", "archives"):
        await create(client, set_id=set_id, workflow_catalog_id="custom")
    fields = {
        "label": "New label",
        "description": "First line\nSecond line",
        "acquisition_mode": "Staff referral",
    }
    edited = await client.put(path, headers=headers(), json={**fields, "edit_token": revision})
    assert edited.status_code == 200
    current = {"edit_token": edited.json()["edit_token"]}
    for set_id in ("maps", "archives"):
        item = (await client.get(BASE + "/" + set_id)).json()
        assert item["workflow_catalog_id"] == "custom"
        assert item["workflow_entry"] == {"workflow_id": "custom", **fields}
        assert item["lock_version"] == 1
    actors[0] = replace(EDITOR, permissions=EDITOR.permissions | {"workflow-catalog:manage"})
    items = (await client.get(url + "/management")).json()
    assert next(row for row in items if row["workflow_id"] == "custom")["used_by_sets"]
    in_use = await client.request("DELETE", path, headers=headers(), json=current)
    assert in_use.status_code == 409
    for set_id in ("maps", "archives"):
        response = await client.patch(
            BASE + "/" + set_id,
            headers=headers(),
            json={"lock_version": 1, "workflow_catalog_id": None},
        )
        assert response.status_code == 200
    deleted = await client.request("DELETE", path, headers=headers(), json=current)
    assert deleted.status_code == 200
    already_deleted = await client.request("DELETE", path, headers=headers(), json=current)
    assert already_deleted.status_code == 404
    remaining = await client.get(url)
    assert not any(row["workflow_id"] == "custom" for row in remaining.json())


@pytest.mark.integration
async def test_stale_and_retried_workflow_writes(api):
    import asyncio

    client, actors = api
    admin = replace(EDITOR, permissions=EDITOR.permissions | {"identity:manage"})
    actors[0] = admin
    url = "/api/v1/admin/workflow-catalog"
    path = url + "/shared"
    entry = {"workflow_id": "shared", "label": "Original"}
    create_key = headers()
    first, retry = await asyncio.gather(
        *(client.post(url, json=entry, headers=create_key) for _ in range(2))
    )
    assert first.status_code == retry.status_code == 201
    assert first.json() == retry.json()
    original = {"edit_token": first.json()["edit_token"]}
    changed_request = await client.post(
        url, json={**entry, "label": "Different"}, headers=create_key
    )
    assert changed_request.status_code == 409
    update_key = headers()
    edit = {**original, "label": "Renamed"}
    updated = await client.put(path, json=edit, headers=update_key)
    assert updated.status_code == 200
    retried_update = await client.put(path, json=edit, headers=update_key)
    assert retried_update.json() == updated.json()
    actors[0] = replace(admin, actor_id="second-admin")
    stale = await client.put(
        path, json={**original, "label": "Original", "description": "Other edit"}, headers=headers()
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_version"
    stale_delete = await client.request("DELETE", path, json=original, headers=headers())
    assert stale_delete.status_code == 409
    listing = await client.get(url)
    shared = next(row for row in listing.json() if row["workflow_id"] == "shared")
    assert shared["label"] == "Renamed"

    delete_key = headers()
    current = {"edit_token": updated.json()["edit_token"]}
    deleted = await client.request("DELETE", path, json=current, headers=delete_key)
    assert deleted.status_code == 200
    recreated = await client.post(url, json=entry, headers=headers())
    assert recreated.status_code == 201
    assert recreated.json()["edit_token"] != original["edit_token"]
    replay = await client.request("DELETE", path, json=current, headers=delete_key)
    assert replay.status_code == 200 and replay.json() == deleted.json()
    stale_delete = await client.request("DELETE", path, json=original, headers=headers())
    assert stale_delete.status_code == 409
    stale_update = await client.put(path, json=edit, headers=update_key)
    assert stale_update.status_code == 409
    actors[0] = EDITOR
    denied_replay = await client.post(url, json=entry, headers=create_key)
    assert denied_replay.status_code == 403
