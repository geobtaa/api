import asyncio
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from test_jobs import MANAGER, setup, submit
from test_managing_sets import api as api
from test_managing_sets import headers

from app.activity import activity
from app.resources.bulk import PUBLISHED_ACCESS, READ_ONLY, REASONS, RETIRED, skip_reason
from app.resources.bulk_models import executions, items
from app.resources.models import projection_requests, resources
from app.sets.models import sets

pytestmark = pytest.mark.integration
BASE = "/api/v1/admin/resource-bulk-actions"
SELECT = "/api/v1/admin/resources/selections"
STAFF = replace(
    MANAGER, permissions=MANAGER.permissions | {"resources:update", "resources:bulk-update"}
)


async def start(api, engine, count=3, query=None):
    client, actor = api
    await setup(api, engine, count)
    actor[0] = STAFF
    selection = await client.post(SELECT, json=query or {}, headers=headers())
    return {
        "selection_id": selection.json()["selection_id"],
        "values": {"schema_provider_s": "Provider", "dct_publisher_sm": ["New", "Second"]},
    }


async def preview(client, payload):
    response = await client.post(BASE, json=payload, headers=headers())
    assert response.status_code == 201, response.text
    return BASE + "/" + response.json()["id"]


async def apply(client, path):
    return await client.put(path + "/confirmation", json={"confirmed": True}, headers=headers())


async def test_bulk_edit_only_changes_checked_matches(api, database_engine):
    client, _ = api
    checked = ["resource-0", "resource-2"]
    payload = await start(api, database_engine, query={"q": "Resource", "ids": checked})
    action = await preview(client, payload)
    assert [row["resource_id"] for row in (await client.get(action)).json()["items"]] == checked
    assert (await apply(client, action)).status_code == 200
    async with database_engine.connect() as conn:
        rows = await conn.execute(
            select(
                resources.c.id, resources.c.schema_provider_s, resources.c.lock_version
            ).order_by(resources.c.id)
        )
        assert rows.all() == [
            ("resource-0", "Provider", 2),
            ("resource-1", None, 1),
            ("resource-2", "Provider", 2),
        ]


async def test_bulk_edit_and_undo_track_exact_values_and_versions(api, database_engine):
    client, actor = api
    payload = await start(api, database_engine, count=262)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "resource-0").values(dct_publisher_sm=[])
        )
        await conn.execute(
            update(resources).where(resources.c.id == "resource-1").values(**payload["values"])
        )
    key = headers()
    first, replay = await asyncio.gather(
        *[client.post(BASE, json=payload, headers=key) for _ in range(2)]
    )
    assert first.status_code == replay.status_code == 201, first.text
    assert first.json() == replay.json()
    assert (
        await client.post(BASE, json={**payload, "clear_fields": ["dct_format_s"]}, headers=key)
    ).status_code == 409
    path = BASE + "/" + first.json()["id"]
    plan = (await client.get(path, params={"limit": 2})).json()
    assert plan["totals"] == {"ready": 261, "unchanged": 1} and plan["applied_at"] is None
    assert plan["items"][0]["changes"]["dct_publisher_sm"] == {
        "before": [],
        "after": ["New", "Second"],
    }
    assert plan["items"][0]["changes"]["schema_provider_s"]["before"] is None
    assert (
        await client.put(path + "/confirmation", headers=headers(), json={"confirmed": False})
    ).status_code == 422
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "resource-2").values(lock_version=2)
        )
    confirmed = await asyncio.gather(apply(client, path), apply(client, path))
    assert all(r.status_code == 200 for r in confirmed), [r.text for r in confirmed]
    receipt = (await client.get(path)).json()
    assert receipt["totals"] == {"changed": 260, "unchanged": 1, "conflict": 1}
    assert receipt["applied_by"] == STAFF.display_name and receipt["applied_at"]
    assert receipt["items"][0]["after_version"] == 2
    async with database_engine.begin() as conn:
        events = (
            select(func.count())
            .select_from(activity)
            .where(activity.c.correlation_id == UUID(first.json()["id"]))
        )
        assert await conn.scalar(events) == 260
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-3")
            .values(lock_version=3, schema_provider_s="Later edit")
        )
    undo = await client.post(path + "/reversions", headers=headers())
    assert undo.status_code == 201, undo.text
    undo_path = BASE + "/" + undo.json()["id"]
    assert (await client.get(undo_path)).json()["totals"] == {"conflict": 1, "ready": 259}
    assert (await apply(client, undo_path)).status_code == 200
    assert (await client.get(undo_path)).json()["reverts"] == first.json()["id"]
    assert (await client.get(BASE)).json()["total"] == 2
    async with database_engine.begin() as conn:
        cols = select(
            resources.c.lock_version, resources.c.dct_publisher_sm, resources.c.schema_provider_s
        )
        assert (await conn.execute(cols.where(resources.c.id == "resource-0"))).one() == (
            3,
            [],
            None,
        )
        assert (await conn.execute(cols.where(resources.c.id == "resource-4"))).one() == (
            3,
            None,
            None,
        )
        assert (
            await conn.scalar(
                select(resources.c.schema_provider_s).where(resources.c.id == "resource-3")
            )
            == "Later edit"
        )
    with pytest.raises(DBAPIError):
        async with database_engine.begin() as conn:
            await conn.execute(update(items).values(changes={}))
    actor[0] = replace(STAFF, set_ids=frozenset())
    assert (await apply(client, path)).status_code == 404
    assert (await client.get(path)).status_code == 404


async def test_bulk_authority_validation_and_atomicity(api, database_engine):
    client, actor = api
    payload = await start(api, database_engine, query={"q": "Resource 1"})
    for change in [
        {"values": {"publication_state": "published"}},
        {"values": {"dct_publisher_sm": "not an array"}},
        {"values": {}},
        {"clear_fields": ["gbl_mdVersion_s"]},
        {"clear_fields": ["schema_provider_s"]},
    ]:
        assert (
            await client.post(BASE, json={**payload, **change}, headers=headers())
        ).status_code == 422
    path = await preview(client, payload)
    for unprivileged in [MANAGER, replace(STAFF, kind="service_account")]:
        actor[0] = unprivileged
        assert (await apply(client, path)).status_code == 403
    actor[0] = replace(STAFF, actor_id="other")
    assert (await apply(client, path)).status_code == 404
    actor[0] = STAFF
    async with database_engine.begin() as conn:
        await conn.execute(
            text("ALTER TABLE resource_bulk_results ADD CONSTRAINT fail_write CHECK(false)")
        )
    assert (await apply(client, path)).status_code == 503
    async with database_engine.begin() as conn:
        assert await conn.scalar(select(func.count()).select_from(executions)) == 0
        assert await conn.scalar(select(func.max(resources.c.lock_version))) == 1
        await conn.execute(text("ALTER TABLE resource_bulk_results DROP CONSTRAINT fail_write"))
    assert (await apply(client, path)).status_code == 200
    assert (await client.get(path)).json()["totals"] == {"changed": 1}


async def test_bulk_clear_unassigned_draft_and_skip_protected_resources(api, database_engine):
    client, actor = api
    job, _ = await setup(api, database_engine, 3)
    actor[0] = STAFF
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(dct_accessRights_s="Legacy value"))
        await conn.execute(
            update(resources).where(resources.c.id == "resource-0").values(set_id=None)
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-1")
            .values(publication_state="published")
        )
    saved = (await client.post(SELECT, json={}, headers=headers())).json()
    assert saved["total"] == 3
    path = await preview(
        client,
        {
            "selection_id": saved["selection_id"],
            "clear_fields": ["dct_accessRights_s"],
        },
    )
    assert (await client.get(path)).json()["totals"] == {"ready": 2, "read_only": 1}
    await submit(client, {**job, "selection": job["selection"][2:]})
    assert (await apply(client, path)).status_code == 200
    report = (await client.get(path)).json()
    assert report["totals"] == {"changed": 1, "read_only": 1, "active_job": 1}
    assert [row["reason"] for row in report["items"]] == [
        None,
        PUBLISHED_ACCESS,
        REASONS["active_job"],
    ]
    assert report["skip_reasons"] == {PUBLISHED_ACCESS: 1, REASONS["active_job"]: 1}
    assert report["items"][0]["changes"]["dct_accessRights_s"] == {
        "before": "Legacy value",
        "after": None,
    }
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    assert (await apply(client, BASE + "/" + undo["id"])).status_code == 200
    async with database_engine.connect() as conn:
        assert (
            await conn.execute(
                select(resources.c.lock_version, resources.c.dct_accessRights_s).where(
                    resources.c.id == "resource-0"
                )
            )
        ).one() == (3, "Legacy value")


PUBLISHER = replace(STAFF, permissions=STAFF.permissions | {"resources:edit-published"})


async def test_bulk_list_edits_preserve_per_resource_values_and_revert(api, database_engine):
    client, actor = api
    selection = (await start(api, database_engine))["selection_id"]
    actor[0] = PUBLISHER
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-0")
            .values(
                publication_state="published",
                dct_subject_sm=["Local", "Water"],
                dct_publisher_sm=["Old", "Keep", "old", "Old"],
                gbl_indexYear_im=[1999, 2000],
            )
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-2")
            .values(dct_subject_sm=["Water", "Lakes"], gbl_indexYear_im=[2000, 2001])
        )
    path = await preview(
        client,
        {
            "selection_id": selection,
            "append_values": {
                "dct_subject_sm": ["Water", "Lakes", "Lakes"],
                "gbl_indexYear_im": [2000, 2001],
            },
            "remove_values": {"dct_publisher_sm": ["Old", "Absent"]},
        },
    )
    plan = (await client.get(path)).json()
    assert plan["totals"] == {"ready": 2, "unchanged": 1}
    first, second, _ = plan["items"]
    assert first["publication_state"] == "published"
    assert first["changes"]["dct_subject_sm"]["after"] == ["Local", "Water", "Lakes"]
    assert first["changes"]["dct_publisher_sm"]["after"] == ["Keep", "old"]
    assert first["changes"]["gbl_indexYear_im"]["after"] == [1999, 2000, 2001]
    assert second["changes"]["dct_subject_sm"] == {"before": None, "after": ["Water", "Lakes"]}
    assert "dct_publisher_sm" not in second["changes"]
    assert (await apply(client, path)).status_code == 200
    async with database_engine.connect() as conn:
        assert (
            await conn.execute(
                select(
                    resources.c.publication_state,
                    resources.c.dct_publisher_sm,
                    resources.c.lock_version,
                ).where(resources.c.id == "resource-0")
            )
        ).one() == ("published", ["Keep", "old"], 2)
        assert (
            await conn.execute(
                select(projection_requests.c.resource_id).order_by(
                    projection_requests.c.resource_id
                )
            )
        ).scalars().all() == ["resource-0", "resource-1"]
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    assert (await apply(client, BASE + "/" + undo["id"])).status_code == 200
    async with database_engine.connect() as conn:
        assert (
            await conn.execute(
                select(
                    resources.c.dct_subject_sm,
                    resources.c.dct_publisher_sm,
                    resources.c.gbl_indexYear_im,
                ).where(resources.c.id == "resource-0")
            )
        ).one() == (["Local", "Water"], ["Old", "Keep", "old", "Old"], [1999, 2000])
        assert (
            await conn.scalar(
                select(resources.c.dct_subject_sm).where(resources.c.id == "resource-1")
            )
            is None
        )
        assert (
            await conn.scalar(
                select(resources.c.lock_version).where(resources.c.id == "resource-2")
            )
            == 1
        )


async def test_published_bulk_permission_and_required_fields(api, database_engine):
    client, actor = api
    await setup(api, database_engine, 4)
    actor[0] = STAFF
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(publication_state="published", gbl_resourceClass_sm=["Maps"])
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-1")
            .values(set_id=None, gbl_resourceClass_sm=["Maps", "Other"])
        )
        await conn.execute(
            update(resources).where(resources.c.id == "resource-2").values(gbl_suppressed_b=True)
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-3")
            .values(publication_state="unpublished")
        )
    selection = (await client.post(SELECT, json={}, headers=headers())).json()["selection_id"]
    payload = {"selection_id": selection, "remove_values": {"gbl_resourceClass_sm": ["Maps"]}}
    path = await preview(client, payload)
    # Only the unpublished Resource is open to staff without the published-edit grant.
    assert (await client.get(path)).json()["totals"] == {"read_only": 3, "ready": 1}
    actor[0] = PUBLISHER
    path = await preview(client, payload)
    assert (await client.get(path)).json()["totals"] == {"read_only": 2, "ready": 2}
    actor[0] = STAFF
    assert (await apply(client, path)).status_code == 200
    assert (await client.get(path)).json()["totals"] == {"read_only": 3, "changed": 1}
    actor[0] = PUBLISHER
    path = await preview(
        client, {"selection_id": selection, "clear_fields": ["gbl_resourceClass_sm"]}
    )
    # The unpublished row changed after this selection was saved.
    assert (await client.get(path)).json()["totals"] == {"read_only": 3, "conflict": 1}
    path = await preview(
        client, {"selection_id": selection, "values": {"dct_accessRights_s": "Public"}}
    )
    assert (await apply(client, path)).status_code == 200
    assert (await client.get(path)).json()["totals"] == {"conflict": 1, "changed": 3}
    # Access Rights is optional and may be reverted.
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    assert (await client.get(BASE + "/" + undo["id"])).json()["totals"] == {"ready": 3}


@pytest.mark.parametrize("change", [{"status": "retired"}, {"deleted_at": func.now()}])
@pytest.mark.parametrize("state", ["draft", "unpublished", "published"])
async def test_set_status_does_not_block_bulk_edits(api, database_engine, change, state):
    payload = await start(api, database_engine)
    client, actor = api
    actor[0] = PUBLISHER
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(publication_state=state))
        await conn.execute(update(sets).values(**change))
    path = await preview(client, payload)
    assert (await client.get(path)).json()["totals"] == {"ready": 3}
    assert (await apply(client, path)).status_code == 200
    assert (await client.get(path)).json()["totals"] == {"changed": 3}
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    assert (await client.get(BASE + "/" + undo["id"])).json()["totals"] == {"ready": 3}


async def test_each_skipped_resource_explains_its_own_reason(api, database_engine):
    selection = (await start(api, database_engine, count=5))["selection_id"]
    client, actor = api
    actor[0] = PUBLISHER
    async with database_engine.begin() as conn:
        for rid, values in {
            "resource-0": {"publication_state": "retired"},
            "resource-1": {"publication_state": "published", "gbl_resourceClass_sm": ["Maps"]},
            "resource-2": {"lock_version": 2},
            "resource-3": {"gbl_resourceClass_sm": None},
            "resource-4": {"gbl_resourceClass_sm": ["Maps"]},
        }.items():
            await conn.execute(update(resources).where(resources.c.id == rid).values(**values))
    path = await preview(
        client, {"selection_id": selection, "remove_values": {"gbl_resourceClass_sm": ["Maps"]}}
    )
    required = (
        "This change would empty Resource Class, required while the Resource is published. "
        "Keep a value or unpublish the Resource first."
    )
    expected = [RETIRED, required, REASONS["conflict"], REASONS["unchanged"], None]
    for state in ("ready", "changed"):
        report = (await client.get(path)).json()
        assert [row["reason"] for row in report["items"]] == expected
        assert report["items"][4]["status"] == state
        assert report["skip_reasons"] == dict.fromkeys(expected[:4], 1)
        # Skip reasons are not repeated as metadata warnings.
        assert not set(report["warnings"]) & set(expected)
        # Reasons cover every page, not only the rows shown.
        page = (await client.get(path, params={"offset": 4, "limit": 1})).json()
        assert page["skip_reasons"] == report["skip_reasons"]
        if state == "ready":
            assert (await apply(client, path)).status_code == 200


def test_history_saved_before_reasons_keeps_a_general_explanation():
    assert skip_reason("read_only", "read_only", []) == READ_ONLY
    assert skip_reason("ready", "changed", []) is None


async def test_invalid_bulk_list_operations(api, database_engine):
    client, _ = api
    selection = (await start(api, database_engine, count=1))["selection_id"]
    for invalid in [
        {"append_values": {"schema_provider_s": ["A"]}},
        {"remove_values": {"lock_version": [1]}},
        {"append_values": {"dct_subject_sm": []}},
        {"remove_values": {"dct_subject_sm": [" "]}},
        {"remove_values": {"dct_subject_sm": [{}]}},
        {"append_values": {"dct_subject_sm": ["bad\x00value"]}},
        {"remove_values": {"gbl_indexYear_im": [True]}},
        {"append_values": {"gbl_indexYear_im": [2**31]}},
        {"remove_values": {"gbl_indexYear_im": ["2000"]}},
        {"values": {"dct_subject_sm": ["A"]}, "append_values": {"dct_subject_sm": ["B"]}},
        {"clear_fields": ["dct_subject_sm"], "remove_values": {"dct_subject_sm": ["B"]}},
        {"append_values": {"dct_subject_sm": ["A"]}, "remove_values": {"dct_subject_sm": ["B"]}},
    ]:
        response = await client.post(
            BASE, json={"selection_id": selection, **invalid}, headers=headers()
        )
        assert response.status_code == 422, invalid


async def test_published_list_rechecks_versions_and_revert_permission(api, database_engine):
    client, actor = api
    selection = (await start(api, database_engine, count=2))["selection_id"]
    actor[0] = PUBLISHER
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(publication_state="published", gbl_indexYear_im=[1998, 1999])
        )
    path = await preview(
        client, {"selection_id": selection, "remove_values": {"gbl_indexYear_im": [1999]}}
    )
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-0")
            .values(lock_version=2, gbl_indexYear_im=[2025])
        )
    assert (await apply(client, path)).status_code == 200
    assert (await client.get(path)).json()["totals"] == {"conflict": 1, "changed": 1}
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    undo_path = BASE + "/" + undo["id"]
    assert (await client.get(undo_path)).json()["totals"] == {"ready": 1}
    actor[0] = STAFF
    assert (await apply(client, undo_path)).status_code == 200
    lost = (await client.get(undo_path)).json()
    assert lost["totals"] == {"read_only": 1}
    # The row was ready at preview, then this account lost published editing access.
    assert lost["items"][0]["reason"] == PUBLISHED_ACCESS
    async with database_engine.connect() as conn:
        assert (
            await conn.execute(select(resources.c.gbl_indexYear_im).order_by(resources.c.id))
        ).scalars().all() == [[2025], [1998]]


async def test_quality_warnings_are_grouped_and_do_not_block_bulk_edits(api, database_engine):
    client, _ = api
    payload = await start(api, database_engine, count=3)
    payload["values"] = {"dct_issued_s": "Spring"}
    path = await preview(client, payload)
    report = (await client.get(path)).json()
    assert report["warnings"]["Date Issued: expected YYYY, YYYY-MM or YYYY-MM-DD"] == 3
    assert (await apply(client, path)).status_code == 200
    async with database_engine.connect() as conn:
        assert list(await conn.scalars(select(resources.c.dct_issued_s))) == ["Spring"] * 3


async def test_bulk_revert_restores_automatic_calculation(api, database_engine):
    client, _ = api
    payload = await start(api, database_engine, count=1)

    async def change(values):
        path = await preview(client, {**payload, "values": values})
        changes = (await client.get(path)).json()["items"][0]["changes"]
        assert not {"index_year_derived", "centroid_derived"}.intersection(changes)
        assert (await apply(client, path)).status_code == 200
        fresh = await client.post(SELECT, json={}, headers=headers())
        payload["selection_id"] = fresh.json()["selection_id"]
        return path, changes

    await change({"gbl_dateRange_drsim": ["2001-2002"], "dcat_bbox": "1,2,3,4"})
    path, _ = await change({"gbl_indexYear_im": [1950], "dcat_centroid": "46,-93"})
    undo = (await client.post(path + "/reversions", headers=headers())).json()
    assert (await apply(client, BASE + "/" + undo["id"])).status_code == 200
    fresh = await client.post(SELECT, json={}, headers=headers())
    payload["selection_id"] = fresh.json()["selection_id"]
    _, changes = await change({"gbl_dateRange_drsim": ["2010-2011"], "dcat_bbox": "2,3,4,5"})
    assert changes["gbl_indexYear_im"] == {"before": [2001, 2002], "after": [2010, 2011]}
    assert changes["dcat_centroid"] == {"before": "3,2", "after": "4,3"}
