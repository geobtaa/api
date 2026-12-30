import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, text, update
from test_managing_sets import create, headers
from test_resources import BASE, preview
from test_resources import api as resource_api

from app.activity import activity
from app.resources.models import distributions, evidence, resources
from app.sets.models import commands, sets
from app.url_ids import encode_id

api = resource_api
pytestmark = pytest.mark.integration


async def seed(api):
    client, actor = api
    actor[0] = replace(actor[0], permissions=actor[0].permissions | {"resources:update"})
    scope = await create(client)
    record = {
        "id": "editor/test",
        "dct_title_s": "Original title",
        "schema_provider_s": "Provider",
        "dct_description_sm": ["One", "Two"],
        "gbl_mdVersion_s": "1.0",
        "gbl_indexYear_im": [1900],
        "dct_references_s": '{"http://schema.org/url":"https://example.org/original"}',
    }
    payload, _ = await preview(client, scope, [record])
    assert (await client.post(BASE + "/imports", headers=headers(), json=payload)).json()[
        "created"
    ] == 1
    return client, actor, scope, record


async def patch(client, body, key=None):
    return await client.patch(
        BASE + "/" + encode_id("editor/test"), params={}, headers=headers(key), json=body
    )


async def test_edit_rechecks_owner_after_waiting_for_set_lock(api, database_engine):
    client, _, origin, _ = await seed(api)
    target = await create(client, set_id="new-manager")
    waiting = asyncio.Event()

    def locking_set(connection, cursor, statement, parameters, context, executemany):
        if "FROM sets" in statement and "FOR UPDATE" in statement:
            waiting.set()

    event.listen(database_engine.sync_engine, "before_cursor_execute", locking_set)
    pending = None
    try:
        async with database_engine.begin() as connection:
            await connection.execute(
                select(sets).where(sets.c.set_id == origin["set_id"]).with_for_update()
            )
            waiting.clear()
            pending = asyncio.create_task(
                patch(client, {"lock_version": 1, "values": {"dct_title_s": "Stale edit"}})
            )
            await asyncio.wait_for(waiting.wait(), timeout=5)
            assert not pending.done()
            # Simulate a reassignment which committed after the edit's first scope read.
            await connection.execute(
                update(resources)
                .where(resources.c.id == "editor/test")
                .values(set_id=target["set_id"], lock_version=2)
            )
        result = await asyncio.wait_for(pending, timeout=5)
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "stale_version"
    finally:
        event.remove(database_engine.sync_engine, "before_cursor_execute", locking_set)
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    async with database_engine.connect() as connection:
        assert await connection.scalar(select(resources.c.dct_title_s)) == "Original title"
        assert await connection.scalar(select(resources.c.set_id)) == target["set_id"]
        assert (
            await connection.scalar(
                select(func.count())
                .select_from(activity)
                .where(activity.c.action == "resource.updated")
            )
            == 0
        )


async def test_selective_edit_explicit_clears_and_receipts(api, database_engine):
    client, _, scope, record = await seed(api)
    contract = (await client.get("/api/v1/admin/contracts/resources")).json()
    assert contract["can_update"] and len(contract["fields"]) > 40
    assert len(contract["distribution_types"]) == 27
    assert not {"id", "publication_state", "gbl_mdVersion_s"} & {
        field["name"] for field in contract["fields"]
    }
    body = {
        "lock_version": 1,
        "values": {
            "dct_title_s": "Updated title",
            "dct_description_sm": [],
            "gbl_georeferenced_b": False,
            "gbl_indexYear_im": [0],
        },
        "clear_fields": ["schema_provider_s"],
    }
    key = uuid4()
    saved = await patch(client, body, key)
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["lock_version"] == 2 and result["editable"]
    assert result["metadata"]["dct_title_s"] == "Updated title"
    assert result["metadata"]["dct_description_sm"] == []
    assert result["metadata"]["gbl_georeferenced_b"] is False
    assert result["metadata"]["gbl_indexYear_im"] == [0]
    assert "schema_provider_s" not in result["metadata"]
    assert "gbl_mdVersion_s" not in result["metadata"]
    assert result["source_record"] == record
    assert result["distributions"][0]["url"] == "https://example.org/original"
    assert (await patch(client, body, key)).json() == result
    assert (
        await patch(client, {**body, "values": {"dct_title_s": "Different"}}, key)
    ).status_code == 409
    assert (await patch(client, body)).status_code == 409
    async with database_engine.connect() as connection:
        assert (
            await connection.scalar(
                select(func.count())
                .select_from(activity)
                .where(activity.c.action == "resource.updated")
            )
            == 1
        )
        assert await connection.scalar(select(evidence.c.source_record)) == record
    assert (await client.get("/api/v1/admin/sets/" + scope["set_id"] + "/activity")).json()[
        "total"
    ] == 3


async def test_erasing_scalar_inputs_clears_saved_values_and_calculated_centroid(
    api, database_engine
):
    client, _, _, _ = await seed(api)
    fields = {
        "b1g_dateAccessioned_dt": "2025-01-01",
        "b1g_dateRetired_dt": "2026-01-01",
        "dcat_bbox": "-97,43,-89,49",
    }
    saved = await patch(client, {"values": fields})
    assert saved.json()["metadata"]["dcat_centroid"] == "46,-93"
    erased = [*fields, "dct_title_s"]
    key = uuid4()
    result = await patch(
        client, {"values": {**dict.fromkeys(erased, ""), "b1g_code_s": "001"}}, key
    )
    assert result.status_code == 200, result.text
    metadata = result.json()["metadata"]
    assert set(erased + ["dcat_centroid"]).isdisjoint(metadata)
    assert metadata["b1g_code_s"] == "001" and metadata["schema_provider_s"] == "Provider"
    async with database_engine.connect() as db:
        details = await db.scalar(
            select(activity.c.details).where(activity.c.idempotency_key == key)
        )
        assert details["clear_fields"] == sorted(erased)


async def test_structured_distributions_order_and_clear(api, database_engine):
    client, _, _, _ = await seed(api)
    links = [
        {"distribution_type_id": 8, "url": "https://example.org/download", "label": "Data"},
        {"distribution_type_id": 7, "url": "https://example.org/page", "label": None},
    ]
    saved = await patch(client, {"lock_version": 1, "distributions": links})
    assert saved.status_code == 200, saved.text
    assert saved.json()["distributions"] == links
    assert (await patch(client, {"lock_version": 2, "distributions": links})).status_code == 422
    async with database_engine.begin() as conn:
        original_id = await conn.scalar(
            update(distributions)
            .where(distributions.c.url == links[0]["url"])
            .values(import_id="upstream-42")
            .returning(distributions.c.id)
        )
    reversed_links = list(reversed(links))
    assert (await patch(client, {"lock_version": 2, "distributions": reversed_links})).json()[
        "distributions"
    ] == reversed_links
    async with database_engine.connect() as conn:
        assert (
            await conn.scalar(
                select(distributions.c.import_id).where(distributions.c.id == original_id)
            )
            == "upstream-42"
        )
    assert (await patch(client, {"lock_version": 3, "distributions": []})).json()[
        "distributions"
    ] == []
    async with database_engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(distributions)) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"values": {"id": "new-id"}},
        {"values": {"b1g_harvestWorkflow_s": "removed"}},
        {"values": {"schema_provider_s": "X"}, "clear_fields": ["schema_provider_s"]},
        {"clear_fields": ["gbl_mdVersion_s"]},
        {"values": {"dct_title_s": " "}},
        {"values": {"schema_provider_s": "  "}},
        {"values": {"dct_description_sm": ["  "]}},
        {"values": {"dct_description_sm": None}},
        {"values": {"dct_accessRights_s": 123}},
        {"values": {"dct_description_sm": "not an array"}},
        {"distributions": None},
        {"distributions": [{"distribution_type_id": 999, "url": "https://example.org"}]},
        {"distributions": [{"distribution_type_id": 7, "url": "https://example.org"}] * 2},
        {"distributions": [{"distribution_type_id": 7, "url": "javascript:alert(1)"}]},
        {"distributions": [{"distribution_type_id": 7, "url": "https://user:secret@example.org"}]},
        {"values": {}},
        {"values": {"dct_title_s": "Original title"}},
    ],
)
async def test_invalid_edits_do_not_write(api, database_engine, changes):
    client, _, _, _ = await seed(api)
    result = await patch(client, {"lock_version": 1, **changes})
    assert result.status_code == 422, result.text
    async with database_engine.connect() as connection:
        assert await connection.scalar(select(resources.c.lock_version)) == 1


async def test_edit_access_scope_and_read_only_states(api, database_engine):
    client, actor, _, _ = await seed(api)
    original = actor[0]
    body = {"lock_version": 1, "values": {"dct_title_s": "Updated"}}
    actor[0] = replace(original, permissions=original.permissions - {"resources:update"})
    assert not (await client.get("/api/v1/admin/contracts/resources")).json()["can_update"]
    assert (await patch(client, body)).status_code == 403
    actor[0] = replace(original, set_ids=frozenset())
    assert (await patch(client, body)).status_code == 404
    actor[0] = replace(original, kind="service_account")
    assert (await patch(client, body)).status_code == 403
    actor[0] = original
    async with database_engine.begin() as connection:
        await connection.execute(update(resources).values(publication_state="published"))
    assert (await patch(client, body)).status_code == 409
    async with database_engine.begin() as connection:
        await connection.execute(update(resources).values(publication_state="draft"))
        await connection.execute(update(sets).values(status="retired"))
    # A retired Set does not stop staff from editing its Resources.
    assert (await client.get(BASE + "/" + encode_id("editor/test"), params={})).json()["editable"]
    assert (await patch(client, body)).status_code == 200


@pytest.mark.parametrize("state", ["draft", "unpublished"])
async def test_ordinary_saves_merge_fields_and_last_edit_wins(api, database_engine, state):
    client, _, _, _ = await seed(api)
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(publication_state=state))
    first, second = await asyncio.gather(
        patch(client, {"values": {"dct_title_s": "First title"}}),
        patch(client, {"values": {"schema_provider_s": "Another institution"}}),
    )
    assert first.status_code == second.status_code == 200
    latest = max((first.json(), second.json()), key=lambda item: item["lock_version"])
    assert latest["metadata"]["dct_title_s"] == "First title"
    assert latest["metadata"]["schema_provider_s"] == "Another institution"
    final = await patch(client, {"values": {"dct_title_s": "Last title"}})
    assert final.status_code == 200
    assert final.json()["metadata"]["dct_title_s"] == "Last title"
    assert final.json()["metadata"]["schema_provider_s"] == "Another institution"
    assert final.json()["lock_version"] == 4


async def test_concurrent_edit_and_atomic_activity_rollback(api, database_engine):
    client, _, _, _ = await seed(api)
    results = await asyncio.gather(
        patch(client, {"lock_version": 1, "values": {"dct_title_s": "A"}}),
        patch(client, {"lock_version": 1, "values": {"dct_title_s": "B"}}),
    )
    assert sorted(result.status_code for result in results) == [200, 409]
    async with database_engine.begin() as connection:
        await connection.execute(
            text("""CREATE FUNCTION reject_edit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.action = 'resource.updated' THEN RAISE EXCEPTION 'test failure';
            END IF; RETURN NEW; END $$""")
        )
        await connection.execute(
            text(
                "CREATE TRIGGER reject_edit BEFORE INSERT ON lifecycle_activity_entries "
                "FOR EACH ROW EXECUTE FUNCTION reject_edit()"
            )
        )
    key = uuid4()
    body = {"lock_version": 2, "values": {"dct_title_s": "Rollback"}, "distributions": []}
    assert (await patch(client, body, key)).status_code == 503
    async with database_engine.begin() as connection:
        assert await connection.scalar(select(resources.c.lock_version)) == 2
        assert await connection.scalar(select(func.count()).select_from(distributions)) == 1
        assert (
            await connection.scalar(
                select(func.count())
                .select_from(commands)
                .where(commands.c.operation.like("resource:%"))
            )
            == 1
        )
        await connection.execute(text("DROP TRIGGER reject_edit ON lifecycle_activity_entries"))
    assert (await patch(client, body, key)).json()["lock_version"] == 3


async def test_edit_key_cannot_be_reused_for_another_resource(api):
    client, _, scope, record = await seed(api)
    payload, _ = await preview(client, scope, [{**record, "id": "editor/other"}])
    assert (
        await client.post(BASE + "/imports", headers=headers(), json=payload)
    ).status_code == 200
    key = uuid4()
    body = {"lock_version": 1, "values": {"dct_title_s": "Updated"}}
    assert (await patch(client, body, key)).status_code == 200
    result = await client.patch(
        BASE + "/" + encode_id("editor/other"), params={}, headers=headers(key), json=body
    )
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "idempotency_conflict"
    assert (await client.get(BASE + "/" + encode_id("editor/other"), params={})).json()[
        "lock_version"
    ] == 1


def test_editor_contract_separates_rights_and_relationships():
    from app.auth import Actor
    from app.resources.editor import contract

    actor = Actor("staff", "user", "Staff", None, frozenset({"resources:read"}))
    result = contract(actor)
    groups = {
        section: {field["name"] for field in result["fields"] if field["section"] == section}
        for section in result["sections"]
    }
    assert "Rights & relationships" not in groups
    assert groups["Rights"] == {
        "dct_rights_sm",
        "dct_rightsHolder_sm",
        "dct_license_sm",
    }
    assert groups["Relationships"] == {
        "dct_relation_sm",
        "pcdm_memberOf_sm",
        "dct_isPartOf_sm",
        "dct_source_sm",
        "dct_isVersionOf_sm",
        "dct_replaces_sm",
    }
    assert "dct_identifier_sm" in groups["Description"]
    assert {"gbl_fileSize_s", "gbl_wxsIdentifier_s"} <= groups["Distributions"]


@pytest.mark.parametrize("legacy_gaps", [False, True])
async def test_published_preview_confirmation_and_pending_projection(
    api, database_engine, legacy_gaps
):
    from datetime import date

    from app.resources.editor import wait_for_public_read
    from app.resources.models import projection_requests

    client, actors, _, record = await seed(api)
    path = BASE + "/" + encode_id(record["id"])
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == record["id"])
            .values(
                publication_state="published",
                b1g_publication_state_s="published",
                dct_language_sm=None if legacy_gaps else ["eng"],
                dct_accessRights_s="Public",
                dct_license_sm=["license"],
                b1g_code_s="test",
                b1g_dct_accrualMethod_s="Manual",
                b1g_dateAccessioned_s=date.today(),
                b1g_language_sm=["English"],
            )
        )
    body = {"lock_version": 1, "values": {"dct_title_s": "Published edit"}}
    assert (
        await client.post(
            path + "/published-edits/preview", headers=headers(), json={"values": body["values"]}
        )
    ).status_code == 422
    assert (
        await client.post(path + "/published-edits/preview", headers=headers(), json=body)
    ).status_code == 403
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    assert (await client.patch(path, headers=headers(), json=body)).status_code == 409
    removed = {**body, "clear_fields": ["gbl_resourceClass_sm"]}
    rejected = await client.post(path + "/published-edits/preview", headers=headers(), json=removed)
    assert rejected.status_code == 422
    erased = {**body, "values": {"dct_title_s": ""}}
    blocked = await client.post(path + "/published-edits/preview", headers=headers(), json=erased)
    assert blocked.status_code == 422 and "Title" in blocked.text
    if legacy_gaps:
        repaired = {**body, "values": {"dct_language_sm": ["eng"]}}
        improved = await client.post(
            path + "/published-edits/preview", headers=headers(), json=repaired
        )
        assert improved.status_code == 200, improved.text
    preview = await client.post(path + "/published-edits/preview", headers=headers(), json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["changes"]["dct_title_s"]["after"] == "Published edit"
    confirm = {"edit": body, "confirmed": True, "preview_id": preview.json()["preview_id"]}
    mismatch = {**confirm, "edit": {**body, "values": {"dct_title_s": "Different"}}}
    assert (
        await client.post(path + "/published-edits", headers=headers(), json=mismatch)
    ).status_code == 409
    key = headers()
    for _ in range(2):
        saved = await client.post(path + "/published-edits", headers=key, json=confirm)
        assert saved.status_code == 200, saved.text
        assert saved.json()["lock_version"] == 2
        assert saved.json()["projection_status"] == "pending"
    async with database_engine.begin() as conn:
        assert await conn.scalar(select(func.count()).select_from(projection_requests)) == 2
    result = await wait_for_public_read(database_engine, saved.json(), timeout=0.1)
    assert result.projection_status == "pending"
    async with database_engine.begin() as conn:
        await conn.execute(update(projection_requests).values(visible_at=func.now()))
    result = await wait_for_public_read(database_engine, saved.json())
    assert result.projection_status == "live"
    newer = {**saved.json(), "lock_version": 3}
    assert (await wait_for_public_read(database_engine, newer)).projection_status == "pending"
    actors[0] = replace(actors[0], set_ids=frozenset())
    assert (
        await client.post(path + "/published-edits", headers=key, json=confirm)
    ).status_code == 404


async def test_publication_round_trip_and_receipts(api, database_engine):
    from app.resources.models import projection_requests

    client, actors, _, record = await seed(api)
    path = BASE + "/" + encode_id(record["id"])
    url = path + "/publication"
    publish = {"lock_version": 1, "target": "published"}
    assert (await client.get(path)).json()["publication_targets"] == []
    assert (await client.put(url, headers=headers(), json=publish)).status_code == 403
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    assert (await client.get(path)).json()["publication_targets"] == ["published", "unpublished"]
    for invalid in ({"confirmed": False}, {"target": "retired"}, {"values": {}}):
        response = await client.put(url, headers=headers(), json={**publish, **invalid})
        assert response.status_code == 422
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(gbl_resourceClass_sm=None))
    incomplete = await client.put(url, headers=headers(), json=publish)
    assert incomplete.status_code == 422
    assert incomplete.json()["detail"]["code"] == "publication_incomplete"
    assert "Resource Class" in incomplete.text and "Metadata version" not in incomplete.text
    assert "Licenses" not in incomplete.text and "Language labels" not in incomplete.text
    complete = {
        "gbl_resourceClass_sm": ["Maps"],
        "dct_language_sm": ["eng"],
        "dct_accessRights_s": "Restricted",
    }
    draft = await patch(client, {"lock_version": 1, "values": complete})
    assert draft.status_code == 200, draft.text
    stale = await client.put(url, headers=headers(), json=publish)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_version"
    publish["lock_version"] = 2
    key = headers()
    for _ in range(2):
        result = await client.put(url, headers=key, json=publish)
        assert result.status_code == 200, result.text
        item = result.json()
        assert item["lock_version"] == 3
        assert (
            item["publication_state"] == item["metadata"]["b1g_publication_state_s"] == "published"
        )
        assert item["publication_targets"] == ["draft", "unpublished"]
        assert item["projection_status"] == "pending"
        assert item["distributions"] == draft.json()["distributions"]
    unpublish = {"lock_version": 3, "target": "unpublished"}
    assert (await client.put(url, headers=key, json=unpublish)).status_code == 409
    result = await client.put(url, headers=headers(), json=unpublish)
    assert result.status_code == 200, result.text
    item = result.json()
    assert item["publication_state"] == item["metadata"]["b1g_publication_state_s"] == "unpublished"
    assert item["projection_status"] == "pending"
    assert item["editable"] and item["publication_targets"] == ["draft", "published"]
    edited = await patch(client, {"lock_version": 4, "values": {"dct_title_s": "Revised"}})
    assert edited.json()["publication_state"] == "unpublished"
    assert edited.json()["projection_status"] == "pending"
    again = await client.put(url, headers=headers(), json={**publish, "lock_version": 5})
    assert again.json()["metadata"]["dct_title_s"] == "Revised"
    assert again.json()["publication_state"] == "published"
    async with database_engine.connect() as conn:
        assert (
            await conn.scalars(
                select(projection_requests.c.resource_version).order_by(
                    projection_requests.c.resource_version
                )
            )
        ).all() == [1, 2, 3, 4, 5, 6]
        events = await conn.scalars(
            select(activity.c.details)
            .where(activity.c.action == "resource.updated")
            .order_by(activity.c.occurred_at)
        )
        assert [(e["from"], e["to"]) for e in events if "from" in e] == [
            ("draft", "published"),
            ("published", "unpublished"),
            ("unpublished", "published"),
        ]
    actors[0] = replace(actors[0], set_ids=frozenset())
    assert (await client.put(url, headers=key, json=publish)).status_code == 404


async def test_withdraw_incomplete_legacy_record_and_enforce_scope(api, database_engine):
    client, actors, _, record = await seed(api)
    path = BASE + "/" + encode_id(record["id"])
    url = path + "/publication"
    unpublish = {"lock_version": 1, "target": "unpublished"}
    staff = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(publication_state="published", gbl_resourceClass_sm=None)
        )
    for actor in (
        replace(staff, kind="service_account"),
        replace(staff, permissions=staff.permissions - {"resources:update"}),
    ):
        actors[0] = actor
        assert (await client.put(url, headers=headers(), json=unpublish)).status_code == 403
    actors[0] = staff
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(status="retired"))
    assert "unpublished" in (await client.get(path)).json()["publication_targets"]
    result = await client.put(url, headers=headers(), json=unpublish)
    assert result.status_code == 200, result.text
    from app.resources.editor import wait_for_public_read
    from app.resources.models import projection_requests

    async with database_engine.begin() as conn:
        await conn.execute(update(projection_requests).values(visible_at=func.now()))
    assert (
        await wait_for_public_read(database_engine, result.json())
    ).projection_status == "unlisted"
    assert (await client.get(path)).json()["projection_status"] == "unlisted"
    publish = {**unpublish, "lock_version": 2, "target": "published"}
    assert (await client.put(url, headers=headers(), json=publish)).status_code == 422
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(gbl_suppressed_b=True))
    assert "published" in (await client.get(path)).json()["publication_targets"]
    assert (await client.put(url, headers=headers(), json=publish)).status_code == 422
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(gbl_suppressed_b=False, set_id=None))
    assert "published" in (await client.get(path)).json()["publication_targets"]
    assert (await client.put(url, headers=headers(), json=publish)).status_code == 422
    draft = await client.put(url, headers=headers(), json={**publish, "target": "draft"})
    assert draft.status_code == 200, draft.text
    assert draft.json()["set_id"] is None


async def test_suppressed_resource_in_deleted_set_can_change_publication(api, database_engine):
    client, actors, scope, record = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    path = BASE + "/" + encode_id(record["id"])
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(deleted_at=func.now()))
        await conn.execute(
            update(resources).values(
                gbl_suppressed_b=True,
                gbl_mdVersion_s="Aardvark",
                dct_language_sm=["eng"],
                dct_accessRights_s="Public",
            )
        )
    for version, state in enumerate(("published", "unpublished", "draft"), 1):
        item = (await client.get(path)).json()
        assert state in item["publication_targets"]
        result = await client.put(
            path + "/publication",
            headers=headers(),
            json={"target": state, "lock_version": version},
        )
        assert result.status_code == 200, result.text
        saved = result.json()
        assert saved["publication_state"] == saved["metadata"]["b1g_publication_state_s"] == state
        assert saved["metadata"]["gbl_suppressed_b"] is True
        assert saved["set_deleted"] and saved["set_id"] == scope["set_id"]


async def test_published_standalone_metadata_edit_requires_review_and_permission(
    api, database_engine
):
    client, actors, _, record = await seed(api)
    path = BASE + "/" + encode_id(record["id"])
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(set_id=None, publication_state="published"))
    assert not (await client.get(path)).json()["editable"]
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    assert (await client.get(path)).json()["editable"]
    body = {"lock_version": 1, "values": {"dct_title_s": "Standalone edit"}}
    preview = await client.post(path + "/published-edits/preview", headers=headers(), json=body)
    assert preview.status_code == 200, preview.text
    result = await client.post(
        path + "/published-edits",
        headers=headers(),
        json={"edit": body, "confirmed": True, "preview_id": preview.json()["preview_id"]},
    )
    assert result.status_code == 200, result.text
    assert result.json()["set_id"] is None and result.json()["publication_state"] == "published"


async def test_search_result_publication_uses_individual_permissions_and_current_version(
    api, database_engine
):
    client, actors, _, record = await seed(api)
    url = BASE + "/" + encode_id(record["id"]) + "/publication"

    async def result():
        page = (await client.get(BASE, params={"q": "Original"})).json()
        assert not page["can_publish"]  # No bulk-update grant
        (item,) = page["items"]
        assert "set_status" not in item["metadata"]
        return item

    assert (await result())["publication_targets"] == []
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    item = await result()
    assert item["publication_targets"] == ["published", "unpublished"]
    command = {"lock_version": item["lock_version"], "target": "unpublished"}
    assert (await client.put(url, headers=headers(), json=command)).status_code == 200
    assert (await client.put(url, headers=headers(), json=command)).status_code == 409
    saved = await result()
    assert saved["publication_state"] == "unpublished"
    assert saved["publication_targets"] == ["draft", "published"]
    assert saved["lock_version"] == item["lock_version"] + 1
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(status="retired"))
    retired_set = await result()
    assert retired_set["publication_targets"] == ["draft", "published"]
    assert retired_set["publication_blocker"] is None
