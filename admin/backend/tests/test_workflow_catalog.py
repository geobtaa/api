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
    assert (await client.get(url)).status_code == 200
    manager = replace(EDITOR, permissions=EDITOR.permissions | {"identity:manage"})
    for denied in (
        EDITOR,
        replace(manager, set_ids=frozenset({"maps"})),
        replace(manager, kind="service_account"),
    ):
        actors[0] = denied
        assert (await client.get(url + "/management")).status_code == 403
        assert (await client.post(url, json=entry, headers=headers())).status_code == 403
        assert (
            await client.put(path, json={"label": "Change"}, headers=headers())
        ).status_code == 403
        assert (await client.delete(path, headers=headers())).status_code == 403

    actors[0] = manager
    assert (await client.post(url, json=entry)).status_code == 422
    for invalid in ({**entry, "workflow_id": ""}, {**entry, "label": "   "}):
        assert (await client.post(url, json=invalid, headers=headers())).status_code == 422
    created = await client.post(url, json=entry, headers=headers())
    assert created.status_code == 201
    assert created.json() == {**entry, "description": "", "acquisition_mode": ""}
    assert (await client.post(url, json=entry, headers=headers())).status_code == 409
    assert (await client.put(path, json=entry, headers=headers())).status_code == 422

    for set_id in ("maps", "archives"):
        await create(client, set_id=set_id, workflow_catalog_id="custom")
    fields = {
        "label": "New label",
        "description": "First line\nSecond line",
        "acquisition_mode": "Staff referral",
    }
    assert (await client.put(path, headers=headers(), json=fields)).status_code == 200
    for set_id in ("maps", "archives"):
        item = (await client.get(BASE + "/" + set_id)).json()
        assert item["workflow_catalog_id"] == "custom"
        assert item["workflow_entry"] == {"workflow_id": "custom", **fields}
        assert item["lock_version"] == 1
    actors[0] = replace(EDITOR, permissions=EDITOR.permissions | {"workflow-catalog:manage"})
    items = (await client.get(url + "/management")).json()
    assert next(row for row in items if row["workflow_id"] == "custom")["used_by_sets"]
    assert (await client.delete(path, headers=headers())).status_code == 409
    for set_id in ("maps", "archives"):
        response = await client.patch(
            BASE + "/" + set_id,
            headers=headers(),
            json={"lock_version": 1, "workflow_catalog_id": None},
        )
        assert response.status_code == 200
    assert (await client.delete(path, headers=headers())).status_code == 200
    assert (await client.delete(path, headers=headers())).status_code == 404
    assert not any(row["workflow_id"] == "custom" for row in (await client.get(url)).json())
