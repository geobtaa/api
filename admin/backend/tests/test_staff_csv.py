"""Staff workflows for Source, Set, Resource and Distribution exchange."""

import csv
import io
import json
from dataclasses import replace
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy import func, select, update
from test_local_password import local_transport as local_transport
from test_local_password import signin
from test_managing_sets import create, headers
from test_resource_csv import document
from test_resource_editor import seed
from test_resources import BASE
from test_resources import api as resource_api

from app.activity import activity
from app.identity import passwords
from app.identity.local_schemas import LocalAccount
from app.resources.distribution_csv import COLUMNS
from app.resources.models import distributions, projection_requests, resources
from app.sets.models import sets
from app.sources import service as source_service

api = resource_api
pytestmark = pytest.mark.integration
RESOURCE = BASE + "/csv"
SOURCE = "/api/v1/admin/sources/csv"
SET = "/api/v1/admin/sets/csv"


async def preview(client, base, mode, source, **scope):
    payload = {**({"mode": mode} if mode else {}), "csv": source, **scope}
    response = await client.post(base + "/preview", headers=headers(), json=payload)
    assert response.status_code == 200, response.text
    report = response.json()
    return {**payload, "preview_hash": report["preview_hash"], "confirmed": True}, report


async def apply(client, base, payload, key=None, status=200):
    response = await client.post(base + "/import", headers=headers(key), json=payload)
    assert response.status_code == status, response.text
    return response.json()


async def test_catalog_create_export_edit_replay_and_scope(api):
    client, actors = api
    notes = 'Review "county, city" maps\nInclude Montréal'
    staff = replace(
        actors[0], permissions=actors[0].permissions | {"sources:create", "sources:update"}
    )
    actors[0] = staff
    for base, name, csv_text in [
        (
            SOURCE,
            "source_id",
            document(
                [
                    "source_id",
                    "title",
                    "description",
                    "content_type",
                    "geographic_scope",
                    "admin_notes",
                ],
                [
                    "Campus",
                    "=Campus",
                    "Historical",
                    '["Maps","Postcards"]',
                    '["Madison, WI"]',
                    "Source only",
                ],
            ),
        ),
        (
            SET,
            "set_id",
            document(
                ["set_id", "source_id", "title", "code", "tags", "set_notes"],
                ["Maps", "Campus", "Maps", "M01", '["a|b","maps, county"]', notes],
            ),
        ),
    ]:
        body, report = await preview(client, base, "create", csv_text)
        assert report["ready"] == 1
        key = uuid4()
        applied = await apply(client, base, body, key)
        assert applied["items"][0]["outcome"] == "created"
        assert await apply(client, base, body, key) == applied
        template = await client.get(base + "/template")
        exported = await client.get(base + "/export")
        assert template.text.splitlines()[0] == exported.text.splitlines()[0]
        exported_row = next(csv.DictReader(io.StringIO(exported.text)))
        if base == SOURCE:
            assert exported_row["admin_notes"] == "Source only"
            assert "set_notes" not in exported_row
            assert exported_row["title"] == "'=Campus"
            assert json.loads(exported_row["content_type"]) == ["Maps", "Postcards"]
            assert json.loads(exported_row["geographic_scope"]) == ["Madison, WI"]
            _, clear = await preview(
                client,
                SOURCE,
                "update",
                document(
                    [name, "lock_version", "content_type__clear"], [exported_row[name], "1", "true"]
                ),
            )
            assert clear["items"][0]["changes"]["content_type"]["after"] == []
        else:
            assert exported_row["set_notes"] == notes
            assert "set_notes__clear" in exported_row
            assert "admin_notes" not in exported_row and "admin_notes__clear" not in exported_row
            assert exported_row["code"] == "M01"
            assert json.loads(exported_row["tags"]) == ["a|b", "maps, county"]
            assert "description" not in exported_row
        field = "tags" if base == SET else "description"
        _, same = await preview(client, base, "update", exported.text)
        assert same["items"][0]["outcome"] == "unchanged"
        identifier = exported_row[name]
        body, report = await preview(
            client,
            base,
            "update",
            document(
                [name, "lock_version", field + "__clear", "title"],
                [identifier, "1", "true", "Renamed"],
            ),
        )
        assert report["items"][0]["clear_fields"] == [field]
        assert report["items"][0]["changes"][field] == (
            {"before": ["a|b", "maps, county"], "after": []}
            if base == SET
            else {"before": "Historical", "after": ""}
        )
        key = uuid4()
        applied = await apply(client, base, body, key)
        assert applied["items"][0]["outcome"] == "updated"
        assert await apply(client, base, body, key) == applied
        await apply(client, base, body, status=409)
        if base == SET:
            exported = await client.get(base + "/export")
            assert next(csv.DictReader(io.StringIO(exported.text)))["tags"] == ""
            _, same = await preview(client, base, "update", exported.text)
            assert same["items"][0]["outcome"] == "unchanged"
            actors[0] = replace(staff, set_ids=frozenset())
            assert len((await client.get(base + "/export")).text.splitlines()) == 1
            await apply(client, base, body, key, status=403)
            actors[0] = staff
    _, invalid = await preview(
        client, SET, "update", "set_id,source_id,lock_version,title\nMaps,Other,2,X"
    )
    assert "Source not found" in invalid["items"][0]["errors"][0]
    body, report = await preview(
        client, SET, "update", "set_id,lock_version,set_notes__clear\nMaps,2,true"
    )
    assert report["items"][0]["changes"]["set_notes"] == {"before": notes, "after": ""}
    await apply(client, SET, body)
    assert (await client.get("/api/v1/admin/sets/Maps")).json()["set_notes"] == ""
    assert (await client.get("/api/v1/admin/sources/Campus")).json()["admin_notes"] == "Source only"
    _, invalid = await preview(client, SET, "create", "set_id,source_id,title\nOther,missing,X")
    assert invalid["ready"] == 0
    actors[0] = replace(staff, permissions=staff.permissions - {"sources:update"})
    assert (
        await client.post(
            SOURCE + "/preview",
            headers=headers(),
            json={"mode": "update", "csv": "source_id\nCampus"},
        )
    ).status_code == 403


async def test_catalog_validation_and_atomic_failure(api, monkeypatch, database_engine):
    client, actors = api
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"sources:create"})
    body, report = await preview(
        client, SOURCE, "create", "source_id,title\na,A\nb,B\nx,first\nx,second\ny,    "
    )
    assert [r["outcome"] for r in report["items"]] == [
        "create",
        "create",
        "invalid",
        "invalid",
        "invalid",
    ]
    original = source_service.write_activity

    async def fail_second(connection, actor, actor_id, source_id, *args, **kwargs):
        if source_id == "b":
            from app.domain import DomainError

            raise DomainError(503, "failed", "Simulated evidence failure")
        return await original(connection, actor, actor_id, source_id, *args, **kwargs)

    monkeypatch.setattr(source_service, "write_activity", fail_second)
    key = uuid4()
    await apply(client, SOURCE, body, key, status=503)
    async with database_engine.connect() as db:
        for table in (source_service.sources, source_service.commands, activity):
            assert await db.scalar(select(func.count()).select_from(table)) == 0
    monkeypatch.setattr(source_service, "write_activity", original)
    assert (await apply(client, SOURCE, body, key))["ready"] == 2
    exported = await client.get(SOURCE + "/export")
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 2
    assert all(row["content_type"] == row["geographic_scope"] == "" for row in rows)


async def test_multi_set_updates_versions_visibility_and_replay(api, database_engine):
    client, actors, first, _ = await seed(api)
    second = await create(client)
    new, _ = await preview(
        client, RESOURCE, "create", "ID,Title\nother,Other", set_id=second["set_id"]
    )
    await apply(client, RESOURCE, new)
    source = "ID,Lock Version,Title\neditor/test,1,A\nother,1,B\nmissing,1,C"
    body, report = await preview(client, RESOURCE, "update", source)
    assert [r["set_id"] for r in report["items"]] == [first["set_id"], second["set_id"], None]
    staff = actors[0]
    actors[0] = replace(staff, set_ids=frozenset({first["set_id"]}))
    _, scoped = await preview(client, RESOURCE, "update", source)
    assert scoped["items"][1]["errors"] == scoped["items"][2]["errors"]
    guidance = scoped["items"][2]["errors"][0]
    assert "use the Resource CSV import page" in guidance
    assert scoped["items"][1]["changes"] == {}
    await apply(client, RESOURCE, body, status=409)
    actors[0] = staff
    key = uuid4()
    assert (await apply(client, RESOURCE, body, key))["ready"] == 2
    async with database_engine.connect() as db:
        assert set(
            await db.scalars(select(activity.c.set_id).where(activity.c.correlation_id == key))
        ) == {first["set_id"], second["set_id"]}
    actors[0] = replace(staff, set_ids=frozenset({first["set_id"]}))
    await apply(client, RESOURCE, body, key, status=403)
    actors[0] = staff
    moved, _ = await preview(client, RESOURCE, "update", "ID,Lock Version,Title\neditor/test,2,C")
    async with database_engine.begin() as db:
        await db.execute(
            update(resources)
            .where(resources.c.id == "editor/test")
            .values(set_id=second["set_id"], lock_version=3)
        )
    await apply(client, RESOURCE, moved, status=409)
    _, mismatched = await preview(
        client,
        RESOURCE,
        "update",
        f"ID,Set ID,Lock Version,Title\neditor/test,{first['set_id']},3,X",
    )
    assert mismatched["ready"] == 0


async def test_assignment_from_resource_detail_reconciles_only_its_intake_row(api):
    client, actors, scope, _ = await seed(api)
    upload, _ = await preview(
        client, RESOURCE, "create", "ID,Title\nfirst,First draft\nsecond,Second draft"
    )
    imported = await apply(client, RESOURCE, upload)
    batch = RESOURCE + "/intake/" + imported["batch_id"]
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:associate"})
    spec = dict(
        source_set_id=None,
        target_set_id=scope["set_id"],
        resource_version=1,
        reason="County collection",
        confirmed=True,
    )
    response = await client.put(BASE + "/first/set", json=spec, headers=headers())
    assert response.status_code == 200, response.text
    queue = (await client.get(batch)).json()
    assert queue["pending"] == 1 and [row["resource_id"] for row in queue["items"]] == ["second"]
    assert (await client.get(batch + "/receipt")).json() == imported


async def test_intake_save_edit_assign_and_replay(api, database_engine):
    client, actors, scope, _ = await seed(api)
    source = "ID,Title,Code\nnew-row,New draft,Legacy\neditor/test,Existing,\nother,Second,\nbad, ,"
    unscoped, report = await preview(client, RESOURCE, "create", source)
    assert report["ready"] == 2
    assert [r["outcome"] for r in report["items"]] == ["create", "skipped", "create", "invalid"]
    upload_key = uuid4()
    saved = await apply(client, RESOURCE, unscoped, upload_key)
    assert saved == await apply(client, RESOURCE, unscoped, upload_key)
    assert saved["items"][0]["outcome"] == "created"
    listing = RESOURCE + "/intake"
    batch = listing + "/" + saved["batch_id"]
    assignment = batch + "/assignments"
    assert (await client.get(batch + "/receipt")).json() == saved
    assert (await client.get(listing)).json()[0]["pending"] == 2
    async with database_engine.connect() as db:
        assert await db.scalar(select(func.count()).select_from(resources)) == 3
    rows = (await client.get(batch + "?limit=1&offset=1")).json()
    assert [r["row_number"] for r in rows["items"]] == [3]
    detail_url = BASE + "/new-row"
    record = (await client.get(detail_url)).json()
    assert record["can_associate"] is False and record["editable"] is True
    assert record["id"] == "new-row" and record["set_id"] is None and record["source_id"] is None
    assert (await client.get(BASE, params={"q": "new-row"})).json()["total"] == 1
    assert "new-row" in (await client.get(RESOURCE + "/export")).text
    staff = actors[0]
    actors[0] = replace(staff, actor_id="colleague")
    assert (await client.get(detail_url)).status_code == 404
    assert (await client.get(BASE, params={"q": "new-row"})).json()["total"] == 0
    assert "new-row" not in (await client.get(RESOURCE + "/export")).text
    assert (await client.get(listing)).json() == []
    assert (await client.get(batch)).status_code == 404
    assert (await client.get(batch + "/receipt")).status_code == 404
    actors[0] = replace(actors[0], permissions=staff.permissions | {"resources:intake-manage"})
    assert (await client.get(batch)).json()["pending"] == 2
    selection = {"set_id": scope["set_id"], "rows": [1]}

    async def plan(body):
        response = await client.post(assignment + "/preview", headers=headers(), json=body)
        assert response.status_code == 200, response.text
        return {**body, "confirmed": True, "preview_hash": response.json()["preview_hash"]}

    body = await plan(selection)
    edit = {"lock_version": 1, "values": {"dct_title_s": "Revised draft"}}
    edited = await client.patch(detail_url, headers=headers(), json=edit)
    assert edited.status_code == 200, edited.text
    assert edited.json()["lock_version"] == 2
    assert (await client.post(assignment, headers=headers(), json=body)).status_code == 409
    body = await plan(selection)
    receipt_headers = headers()
    assigned = await client.post(assignment, headers=receipt_headers, json=body)
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["items"][0]["outcome"] == "assigned"
    assert (
        await client.post(assignment, headers=receipt_headers, json=body)
    ).json() == assigned.json()
    assert (await client.get(batch)).json()["pending"] == 1
    from app.resources.intake_models import batches
    from app.resources.models import evidence

    async with database_engine.connect() as db:
        assert (
            await db.scalar(select(resources.c.dct_title_s).where(resources.c.id == "new-row"))
            == "Revised draft"
        )
        assert await db.scalar(select(batches.c.original_csv)) == unscoped["csv"]
        record = await db.scalar(
            select(evidence.c.source_record).where(evidence.c.resource_id == "new-row")
        )
        assert "Legacy" in record["geomg_v1_source"].values()
    body = await plan({"set_id": scope["set_id"], "rows": None})
    applied = await client.post(assignment, headers=headers(), json=body)
    assert [r["outcome"] for r in applied.json()["items"]] == ["assigned"]
    assert [r["resource_id"] for r in (await client.get(batch)).json()["items"]] == []
    actors[0] = replace(actors[0], set_ids=frozenset())
    assert (
        await client.post(assignment, headers=receipt_headers, json=selection)
    ).status_code == 422
    assert (
        await client.post(assignment + "/preview", headers=headers(), json=selection)
    ).status_code == 404
    actors[0] = replace(staff, kind="service_account")
    assert (await client.get(listing)).status_code == 403


async def test_legacy_template_and_draft_defaults(api):
    client, _, scope, _ = await seed(api)
    source = document(
        [
            "ID",
            "Title",
            "Language",
            "B1G Language",
            "Publication State",
            "Code",
            "Date Accessioned",
            "Accrual Method",
        ],
        *[
            [f"sample-{i}", "Sample", "eng", "", "", "Old", "2020-01-01", "Harvest"]
            for i in range(4)
        ],
    )
    body, report = await preview(client, RESOURCE, "create", source, set_id=scope["set_id"])
    assert report["ready"] == 4
    row = report["items"][0]
    assert row["changes"]["gbl_resourceClass_sm"]["after"] == ["Other"]
    assert "gbl_mdVersion_s" not in row["supplied_fields"]
    assert not any(w.startswith("For publication") for w in row["warnings"])
    assert not any("Missing publication-schema" in w for w in row["warnings"])
    await apply(client, RESOURCE, body)
    saved = (await client.get(BASE + "/sample-0")).json()
    assert "gbl_mdVersion_s" not in saved["metadata"]
    assert "gbl_mdVersion_s" not in saved["source_record"]
    assert saved["source_record"]["geomg_v1_source"]["Code"] == "Old"
    assert saved["metadata"]["b1g_code_s"] == "Old"
    assert saved["publication_state"] == "draft"
    crosswalk = (await client.get(RESOURCE + "/crosswalk")).text
    assert "b1g_publication_state_s" in crosswalk and "B1G Language,b1g_language_sm" in crosswalk


async def test_distribution_group_import_roundtrip_and_preview_binding(api, database_engine):
    client, _, _, _ = await seed(api)
    header = ",".join(COLUMNS)
    a = "editor/test,download,https://example.org/a,A"
    b = "editor/test,download,https://example.org/b,B"
    body, report = await preview(client, RESOURCE, "add_links", "\n".join([header, a, b]))
    assert report["items"][0]["input_rows"] == [1, 2]
    assert len(report["items"][0]["changes"]["distributions"]["after"]) == 3
    key = uuid4()
    result = await apply(client, RESOURCE, body, key)
    assert await apply(client, RESOURCE, body, key) == result
    async with database_engine.connect() as db:
        saved_links = dict(
            (await db.execute(select(distributions.c.url, distributions.c.id))).all()
        )
    exported = await client.get(RESOURCE + "/distributions/export")
    assert (await client.get(RESOURCE + "/distributions/template")).text.strip() == header
    assert (await preview(client, RESOURCE, "replace_links", exported.text))[1]["ready"] == 0
    _, conflict = await preview(
        client, RESOURCE, "add_links", "\n".join([header, a.replace(",A", ",New")])
    )
    assert any("Conflicting labels" in e for e in conflict["items"][0]["errors"])
    _, invalid = await preview(
        client,
        RESOURCE,
        "replace_links",
        "\n".join([header, b, "editor/test,unknown,https://example.org/c,C"]),
    )
    assert invalid["ready"] == 0 and "Row 2" in invalid["items"][0]["errors"][0]
    body, report = await preview(
        client, RESOURCE, "replace_links", "\n".join([header, b, a.replace(",A", ",New")])
    )
    assert report["items"][0]["link_changes"] == {
        "added": 0,
        "removed": 1,
        "relabeled": 1,
        "reordered": True,
    }
    change = report["items"][0]["changes"]["distributions"]
    assert [r["label"] for r in change["after"]] == ["B", "New"] and len(change["before"]) == 3
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(lock_version=resources.c.lock_version + 1))
    await apply(client, RESOURCE, body, status=409)
    body, _ = await preview(client, RESOURCE, "replace_links", body["csv"])
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as db:
        after = dict((await db.execute(select(distributions.c.url, distributions.c.id))).all())
        assert after == {
            url: link_id for url, link_id in saved_links.items() if not url.endswith("/original")
        }
        assert list(
            await db.scalars(select(distributions.c.label).order_by(distributions.c.position))
        ) == ["B", "New"]


@pytest.mark.parametrize("mode", ["add_links", "replace_links"])
async def test_distribution_import_rechecks_published_edit_access(api, database_engine, mode):
    client, actors, scope, _ = await seed(api)
    staff = actors[0]
    publisher = replace(staff, permissions=staff.permissions | {"resources:edit-published"})
    async with database_engine.begin() as db:
        await db.execute(
            update(resources).values(
                publication_state="published",
                b1g_publication_state_s="published",
                gbl_suppressed_b=True,
            )
        )
    source = document(COLUMNS, ["editor/test", "download", "https://example.org/new", "New"])
    actors[0] = publisher
    other = await create(client)
    _, outside = await preview(client, RESOURCE, mode, source, set_id=other["set_id"])
    assert outside["ready"] == 0 and outside["items"][0]["changes"] == {}
    assert scope["set_id"] not in str(outside["items"][0])
    body, plan = await preview(client, RESOURCE, mode, source, set_id=scope["set_id"])
    assert plan["ready"] == 1, plan
    assert "Changes will be public" in str(plan["items"][0]["warnings"])
    actors[0] = staff
    _, denied = await preview(client, RESOURCE, mode, source)
    assert denied["ready"] == 0 and "permission" in str(denied["items"][0]["errors"])
    await apply(client, RESOURCE, body, status=409)
    actors[0] = publisher
    await apply(client, RESOURCE, body)
    async with database_engine.begin() as db:
        assert (
            await db.execute(
                select(
                    resources.c.publication_state,
                    resources.c.b1g_publication_state_s,
                    resources.c.lock_version,
                )
            )
        ).one() == ("published", "published", 2)
        assert await db.scalar(select(func.max(projection_requests.c.resource_version))) == 2
        labels = await db.scalars(select(distributions.c.label).order_by(distributions.c.position))
        assert list(labels) == ([None, "New"] if mode == "add_links" else ["New"])
        assert await db.scalar(select(resources.c.gbl_suppressed_b)) is True


async def test_intake_failed_assignment_rolls_back_and_rechecks_asserted_set(api, monkeypatch):
    from app.domain import DomainError
    from app.resources import intake

    client, _, scope, _ = await seed(api)
    source = f"ID,Title,Set ID\nnew,New,{scope['set_id']}\nwrong,Wrong,another-set"
    body, _ = await preview(client, RESOURCE, "create", source)
    saved = await apply(client, RESOURCE, body)
    batch = RESOURCE + "/intake/" + saved["batch_id"]
    url = batch + "/assignments"
    selection = {"set_id": scope["set_id"], "rows": None}
    plan = (await client.post(url + "/preview", json=selection, headers=headers())).json()
    assert [r["outcome"] for r in plan["items"]] == ["assign", "invalid"]
    confirm = {**selection, "confirmed": True, "preview_hash": plan["preview_hash"]}
    key = headers()

    async def fail(*args):
        raise DomainError(503, "unavailable", "Simulated audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(intake, "log", fail)
        assert (await client.post(url, json=confirm, headers=key)).status_code == 503
    assert (await client.get(batch)).json()["pending"] == 2
    response = await client.post(url, json=confirm, headers=key)
    assert response.status_code == 200, response.text
    assert [r["outcome"] for r in response.json()["items"]] == ["assigned", "invalid"]
    assert (await client.get(batch)).json()["pending"] == 1


async def test_optional_set_migration_preserves_saved_pending_drafts(api, database_engine):
    from alembic import command
    from conftest import alembic_config
    from sqlalchemy import text

    from app.identity.actors import actor_identity

    client, actors = api
    batch_id = uuid4()
    async with database_engine.begin() as db:
        await db.run_sync(lambda sync: command.downgrade(alembic_config(sync), "intake_01"))
        actor_id = await actor_identity(db, actors[0])
        await db.execute(
            text("""INSERT INTO resource_intake_batches
            (id,actor_id,receipt_key,original_csv,headings) VALUES
            (:id,:actor,:key,'ID,Title,Publication State','["ID","Title","Publication State"]')"""),
            {"id": batch_id, "actor": actor_id, "key": uuid4()},
        )
        await db.execute(
            text("""INSERT INTO resource_intake_drafts
            (batch_id,row_number,resource_id,title,cells) VALUES
            (:id,1,'before-migration','Saved map',
             '["before-migration","Saved map","published"]')"""),
            {"id": batch_id},
        )
        await db.run_sync(lambda sync: command.upgrade(alembic_config(sync), "head"))
    res = await client.get(BASE + "/before-migration")
    assert res.status_code == 200, res.text
    assert res.json()["set_id"] is None and res.json()["metadata"]["dct_title_s"] == "Saved map"
    assert res.json()["publication_state"] == "draft"
    assert res.json()["source_record"]["geomg_v1_source"]["Publication State"] == "published"
    page = (await client.get(RESOURCE + "/intake/" + str(batch_id))).json()
    assert page["items"][0]["catalog_id"] == "before-migration"


async def test_import_without_set_grants_and_update_before_assignment(api):
    client, actors = api
    staff = actors[0]
    actors[0] = replace(
        staff, permissions=frozenset({"resources:read", "resources:import"}), set_ids=frozenset()
    )
    body, plan = await preview(client, RESOURCE, "create", "ID,Title\nstandalone,Independent map")
    assert plan["ready"] == 1
    saved = await apply(client, RESOURCE, body)
    batch = RESOURCE + "/intake/" + saved["batch_id"]
    assert (await client.get(batch)).json()["items"][0]["catalog_id"] == "standalone"
    assert (await client.get(BASE + "/standalone/metadata")).json()[
        "dct_title_s"
    ] == "Independent map"
    assert (await client.get(BASE + "/standalone/relationships")).status_code == 200
    actors[0] = replace(
        staff, permissions=staff.permissions | {"resources:update"}, set_ids=frozenset()
    )
    body, plan = await preview(
        client, RESOURCE, "update", "ID,Lock Version,Title\nstandalone,1,Edited map"
    )
    assert plan["ready"] == 1
    assert (await apply(client, RESOURCE, body))["items"][0]["outcome"] == "updated"
    updated = (await client.get(BASE + "/standalone")).json()
    assert updated["set_id"] is None and updated["metadata"]["dct_title_s"] == "Edited map"


async def test_default_resource_import_creates_and_updates_by_id(api, database_engine):
    client, actors, scope, _ = await seed(api)
    source = "ID,Title\nnew-map,New map\neditor/test,Revised title"
    body, planned = await preview(client, RESOURCE, None, source)
    assert [r["outcome"] for r in planned["items"]] == ["create", "update"]
    assert [r["set_id"] for r in planned["items"]] == [None, scope["set_id"]]
    key = uuid4()
    saved = await apply(client, RESOURCE, body, key)
    assert saved == await apply(client, RESOURCE, body, key)
    assert [r["outcome"] for r in saved["items"]] == ["created", "updated"]
    batch = RESOURCE + "/intake/" + saved["batch_id"]
    assert (await client.get(batch)).json()["pending"] == 1
    assert (await client.get(batch + "/receipt")).json() == saved
    _, repeated = await preview(client, RESOURCE, None, source)
    assert [r["outcome"] for r in repeated["items"]] == ["unchanged", "unchanged"]

    changed, _ = await preview(client, RESOURCE, None, source.replace("New map", "Changed map"))
    async with database_engine.begin() as db:
        await db.execute(
            update(resources).where(resources.c.id == "new-map").values(lock_version=2)
        )
    await apply(client, RESOURCE, changed, status=409)
    # Old spreadsheets remain usable even when their version predates the latest save.
    for heading in ("Lock Version", "lock_version"):
        _, legacy = await preview(
            client, RESOURCE, None, f"ID,Title,{heading}\nnew-map,Changed map,1"
        )
        assert legacy["items"][0]["outcome"] == "update"

    actors[0] = replace(actors[0], set_ids=frozenset())
    await apply(client, RESOURCE, body, key, status=403)
    assert (await client.get(batch + "/receipt")).status_code == 403
    _, hidden = await preview(client, RESOURCE, None, source)
    assert hidden["items"][1]["outcome"] == "invalid"
    assert hidden["items"][1]["changes"] == {}


@pytest.fixture
async def csv_admin(database_engine, local_transport):
    # Resolve the standard catalog grants through a real session, without injecting an Actor.
    account = LocalAccount(
        email="importer@example.edu",
        permissions=["identity:manage", "resources:import"],
        set_ids=None,
    )
    setup = await passwords.provision(database_engine, None, account, uuid4(), bootstrap=True)
    async with httpx2.AsyncClient(
        transport=local_transport, base_url="https://testserver/admin"
    ) as client:
        signed = await signin(client, account.email, setup["setup_code"])
        assert signed.status_code == 200, signed.text
        yield client


async def test_resource_spreadsheet_updates_existing_states_in_place(
    api, database_engine, csv_admin
):
    # These records belong to another staff member and span two Sets plus unassigned intake.
    client, _, scope, _ = await seed(api)
    other = await create(client)
    new, _ = await preview(
        client, RESOURCE, None, "ID,Title\nsecond,Second", set_id=other["set_id"]
    )
    await apply(client, RESOURCE, new)
    unassigned, _ = await preview(client, RESOURCE, None, "ID,Title\nthird,Third")
    await apply(client, RESOURCE, unassigned)
    async with database_engine.begin() as db:
        for identifier, state in [("editor/test", "published"), ("second", "unpublished")]:
            await db.execute(
                update(resources)
                .where(resources.c.id == identifier)
                .values(publication_state=state, b1g_publication_state_s=state)
            )
    # Use the actual UI payloads. Do not repair the file with the test CSV builder.
    exported = await csv_admin.get(RESOURCE + "/export")
    assert exported.status_code == 200, exported.text
    rows = list(csv.reader(io.StringIO(exported.text)))
    for cells in rows[1:]:
        cells[rows[0].index("Title")] += " revised"
    payload = {"csv": document(*rows)}
    # A link from one Set preselects it. Clearing the filter must unblock the same file.
    scoped = await csv_admin.post(
        RESOURCE + "/preview", headers=headers(), json={**payload, "set_id": scope["set_id"]}
    )
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["ready"] == 1
    assert all("All accessible Resources" in str(r["errors"]) for r in scoped.json()["items"][1:])
    response = await csv_admin.post(RESOURCE + "/preview", headers=headers(), json=payload)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert [r["outcome"] for r in plan["items"]] == ["update"] * 3, plan
    assert "published" in str(plan["items"][0]["warnings"])
    body = {**payload, "preview_hash": plan["preview_hash"], "confirmed": True}
    key = uuid4()
    result = await apply(csv_admin, RESOURCE, body, key)
    assert [r["outcome"] for r in result["items"]] == ["updated"] * 3
    assert result == await apply(csv_admin, RESOURCE, body, key)
    async with database_engine.connect() as db:
        saved = (await db.execute(select(resources).order_by(resources.c.id))).mappings().all()
        assert [(r["id"], r["set_id"], r["publication_state"]) for r in saved] == [
            ("editor/test", scope["set_id"], "published"),
            ("second", other["set_id"], "unpublished"),
            ("third", None, "draft"),
        ]
        assert all(r["lock_version"] == 2 and r["dct_title_s"].endswith(" revised") for r in saved)


async def test_csv_creates_and_transitions_profile_publication_states(api, database_engine):
    client, actors, scope, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    states = ("draft", "published", "unpublished")
    source = document(
        [
            "ID",
            "Title",
            "Description",
            "Language",
            "B1G Language",
            "Access Rights",
            "Provider",
            "License",
            "Publication State",
        ],
        *[
            [
                state,
                "Map",
                "County map",
                "eng",
                "",
                "Public",
                "",
                "",
                state.title(),
            ]
            for state in states
        ],
    )
    body, plan = await preview(client, RESOURCE, None, source, set_id=scope["set_id"])
    assert plan["ready"] == len(states), plan
    assert [r["changes"]["publication_state"]["after"] for r in plan["items"]] == list(states)
    await apply(client, RESOURCE, body)
    # Only change the state, including returning an unpublished record to draft.
    transitions = list(zip(states, states[1:] + states[:1], strict=True))
    source = document(["id", "b1g_publication_state_s"], *transitions)
    body, plan = await preview(client, RESOURCE, None, source)
    assert [r["changes"] for r in plan["items"]] == [
        {"publication_state": {"before": before, "after": after}} for before, after in transitions
    ]
    key = uuid4()
    result = await apply(client, RESOURCE, body, key)
    assert result == await apply(client, RESOURCE, body, key)
    _, repeated = await preview(client, RESOURCE, None, source)
    assert [r["outcome"] for r in repeated["items"]] == ["unchanged"] * len(states)
    async with database_engine.connect() as db:
        saved = (
            (await db.execute(select(resources).where(resources.c.id.in_(states)))).mappings().all()
        )
        assert len(saved) == len(states)
        for row in saved:
            assert (
                row["publication_state"]
                == row["b1g_publication_state_s"]
                == dict(transitions)[row["id"]]
            )
            assert row["lock_version"] == 2
        details = await db.scalars(
            select(activity.c.details).where(activity.c.correlation_id == key)
        )
        assert {(item["from"], item["to"]) for item in details} == set(transitions)
        assert await db.scalar(
            select(func.count())
            .select_from(projection_requests)
            .where(projection_requests.c.resource_version == 2)
        ) == len(states)


async def test_legacy_retired_state_can_roundtrip_or_return_to_draft(api, database_engine):
    client, actors, _, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    async with database_engine.begin() as db:
        await db.execute(
            update(resources).values(publication_state="retired", b1g_publication_state_s="retired")
        )
    # Unmodified historical IDs and state must survive a spreadsheet round trip.
    row = "id,b1g_publication_state_s\neditor/test,"
    _, same = await preview(client, RESOURCE, None, row + "retired")
    assert same["items"][0]["outcome"] == "unchanged"
    _, invalid = await preview(client, RESOURCE, None, row + "published")
    assert "Restore" in str(invalid["items"][0]["errors"])
    body, plan = await preview(client, RESOURCE, None, row + "draft")
    assert plan["ready"] == 1
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as db:
        assert await db.scalar(select(resources.c.publication_state)) == "draft"


async def test_csv_validates_publication_against_final_metadata_and_rechecks_access(api):
    client, actors, scope, _ = await seed(api)
    staff = actors[0]
    publish = "ID,Publication State\neditor/test,published"
    _, denied = await preview(client, RESOURCE, None, publish)
    assert "permission" in str(denied["items"][0]["errors"])
    actors[0] = replace(staff, permissions=staff.permissions | {"resources:edit-published"})
    _, invalid = await preview(
        client,
        RESOURCE,
        None,
        "ID,Resource Class,Publication State\neditor/test,,published\nnew,,unknown",
    )
    assert invalid["ready"] == 0
    assert "Before publishing" in str(invalid["items"][0]["errors"])
    assert "Publication State" in str(invalid["items"][1]["errors"])
    source = (
        "ID,Metadata Version,Language,B1G Language,License,Access Rights,publication_state\n"
        "editor/test,Aardvark,eng,English,https://example.org/license,Public,published"
    )
    body, plan = await preview(client, RESOURCE, None, source, set_id=scope["set_id"])
    assert plan["ready"] == 1, plan
    actors[0] = staff
    await apply(client, RESOURCE, body, status=409)
    actors[0] = replace(staff, permissions=staff.permissions | {"resources:edit-published"})
    await apply(client, RESOURCE, body)
    source = "ID,Provider,License,B1G Language\neditor/test,,,"
    body, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 1, plan
    assert set(plan["items"][0]["clear_fields"]) == {
        "schema_provider_s",
        "dct_license_sm",
    }
    await apply(client, RESOURCE, body)
    saved = next(csv.DictReader(io.StringIO((await client.get(RESOURCE + "/export")).text)))
    assert saved["Publication State"] == "published"
    assert saved["Institutional Holdings"] == saved["License"] == ""
    # Removing a required field is allowed when unpublishing in the same row.
    source = "ID,Resource Class,Publication State\neditor/test,,unpublished"
    body, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 1
    await apply(client, RESOURCE, body)
    _, preserved = await preview(client, RESOURCE, None, "ID,Publication State\neditor/test,")
    assert preserved["items"][0]["outcome"] == "unchanged"
    # Files exported before Publication State was added must still work.
    legacy = {
        "csv": document(
            ["ID", "Title", "CSV Encoding"], ["editor/test", "Legacy file edit", "geomg-v1"]
        )
    }
    result = await client.post(RESOURCE + "/preview", headers=headers(), json=legacy)
    assert result.status_code == 200
    assert list(result.json()["items"][0]["changes"]) == ["dct_title_s"]


async def test_csv_publication_round_trip_for_existing_standalone_resource(api, database_engine):
    client, actors, _, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    async with database_engine.begin() as db:
        await db.execute(
            update(resources).values(
                set_id=None,
                gbl_mdVersion_s="Aardvark",
                dct_language_sm=["eng"],
                dct_accessRights_s="Public",
            )
        )
    for state in ("published", "unpublished", "draft"):
        body, plan = await preview(
            client, RESOURCE, None, f"ID,Publication State\neditor/test,{state}"
        )
        assert plan["ready"] == 1, plan
        await apply(client, RESOURCE, body)
        async with database_engine.connect() as db:
            assert (
                await db.execute(select(resources.c.set_id, resources.c.publication_state))
            ).one() == (None, state)


@pytest.mark.parametrize("deleted", [False, True])
async def test_csv_publication_preserves_suppression_and_managing_set(
    api, database_engine, deleted
):
    client, actors, scope, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    async with database_engine.begin() as db:
        await db.execute(
            update(sets).values(deleted_at=func.now())
            if deleted
            else update(sets).values(status="retired")
        )
        await db.execute(
            update(resources).values(
                gbl_suppressed_b=True,
                gbl_mdVersion_s="Aardvark",
                dct_language_sm=["eng"],
                dct_accessRights_s="Public",
            )
        )
    for state in ("published", "unpublished", "draft"):
        body, plan = await preview(
            client,
            RESOURCE,
            None,
            f"ID,Publication State\neditor/test,{state}",
            set_id=None if deleted else scope["set_id"],
        )
        assert plan["ready"] == 1, plan
        key = uuid4()
        saved = await apply(client, RESOURCE, body, key)
        assert await apply(client, RESOURCE, body, key) == saved
        async with database_engine.connect() as db:
            assert (
                await db.execute(
                    select(
                        resources.c.set_id,
                        resources.c.publication_state,
                        resources.c.gbl_suppressed_b,
                    )
                )
            ).one() == (scope["set_id"], state, True)
    if not deleted:
        _, restricted = await preview(
            client,
            RESOURCE,
            None,
            "ID,Title,Publication State\neditor/test,Edited,published\nnew,New,draft",
            set_id=scope["set_id"],
        )
        # Existing Resources stay editable. New ones need a Set that is not retired.
        edited, new = restricted["items"]
        assert edited["outcome"] == "update" and not edited["errors"]
        assert new["outcome"] == "invalid" and "retired" in str(new["errors"])
    actors[0] = replace(actors[0], set_ids=frozenset())
    # Explicit Set scope returns 404 before an inaccessible receipt can be read.
    await apply(client, RESOURCE, body, key, status=403 if deleted else 404)


@pytest.mark.parametrize("mode", ["create", "upsert"])
async def test_csv_creates_standalone_resources_in_requested_state(api, database_engine, mode):
    client, actors = api
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions | {"resources:update", "resources:edit-published"},
    )
    source = (
        "id,dct_title_s,b1g_publication_state_s\n"
        "public,Map,published\nhidden,Atlas,unpublished\nwork,,\nincomplete,,published"
    )
    body, plan = await preview(client, RESOURCE, mode, source)
    assert plan["ready"] == 3, plan
    assert "Title" in str(plan["items"][3]["errors"])
    key = uuid4()
    result = await apply(client, RESOURCE, body, key)
    assert await apply(client, RESOURCE, body, key) == result
    async with database_engine.connect() as db:
        rows = await db.execute(
            select(
                resources.c.id,
                resources.c.set_id,
                resources.c.publication_state,
                resources.c.b1g_publication_state_s,
            )
        )
        assert set(rows) == {
            ("public", None, "published", "published"),
            ("hidden", None, "unpublished", "unpublished"),
            ("work", None, "draft", "draft"),
        }
        assert set(await db.scalars(select(projection_requests.c.resource_id))) == {
            "public",
            "hidden",
            "work",
        }
    exported = await client.get(RESOURCE + "/export")
    _, again = await preview(client, RESOURCE, "upsert", exported.text)
    assert [item["outcome"] for item in again["items"]] == ["unchanged"] * 3


async def test_csv_rejects_blocked_state_changes_without_applying_metadata(api, database_engine):
    client, actors, _, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(gbl_suppressed_b=True, gbl_resourceClass_sm=None))
    source = (
        "ID,Title,Publication State\neditor/test,Do not save,published\n"
        "unassigned,No Set,unpublished\nready,Ready,draft"
    )
    body, plan = await preview(client, RESOURCE, None, source)
    suppressed, unassigned, ready = plan["items"]
    assert "Before publishing" in str(suppressed["errors"])
    assert unassigned["outcome"] == "create"
    assert ready["outcome"] == "create" and plan["ready"] == 2
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as db:
        assert dict((await db.execute(select(resources.c.id, resources.c.dct_title_s))).all()) == {
            "editor/test": "Original title",
            "unassigned": "No Set",
            "ready": "Ready",
        }


async def test_resource_spreadsheet_reports_restrictions_without_exposing_hidden_rows(
    api, database_engine
):
    client, actors, scope, _ = await seed(api)
    other = await create(client)
    source = "ID,Title\neditor/test,Edited"
    staff = actors[0]
    _, wrong = await preview(client, RESOURCE, None, source, set_id=other["set_id"])
    assert "All accessible Resources" in str(wrong["items"][0]["errors"])
    actors[0] = replace(staff, set_ids=frozenset({other["set_id"]}))
    _, hidden = await preview(client, RESOURCE, None, source)
    row = hidden["items"][0]
    assert "access" in str(row["errors"])
    assert row["set_id"] is None and row["changes"] == {} and scope["set_id"] not in str(row)
    actors[0] = replace(staff, permissions=staff.permissions - {"sources:read"})
    _, restricted = await preview(client, RESOURCE, None, source)
    assert "Source read" in str(restricted["items"][0]["errors"])
    actors[0] = staff
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(publication_state="published"))
    _, denied = await preview(client, RESOURCE, None, source)
    assert "permission" in str(denied["items"][0]["errors"])
    actors[0] = replace(staff, permissions=staff.permissions | {"resources:edit-published"})
    _, removing = await preview(
        client, RESOURCE, None, "ID,Title,Resource Class\neditor/test,Edited,"
    )
    assert "Resource Class" in str(removing["items"][0]["errors"])
    assert removing["ready"] == 0
    body, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 1
    actors[0] = staff
    await apply(client, RESOURCE, body, status=409)
    async with database_engine.begin() as db:
        await db.execute(
            update(sets).where(sets.c.set_id == scope["set_id"]).values(status="retired")
        )
    actors[0] = replace(staff, permissions=staff.permissions | {"resources:edit-published"})
    body, retired = await preview(client, RESOURCE, None, source)
    assert retired["ready"] == 1, retired
    # Applying and replaying the receipt need no extra grant for the retired Set.
    key = uuid4()
    saved = await apply(client, RESOURCE, body, key)
    assert await apply(client, RESOURCE, body, key) == saved


async def test_default_resource_import_respects_create_and_update_grants(api):
    client, actors = api
    staff = actors[0]
    actors[0] = replace(
        staff, permissions=frozenset({"resources:read", "resources:import"}), set_ids=frozenset()
    )
    _, denied = await preview(
        client, RESOURCE, None, "ID,Title,Publication State\nsolo,Map,published"
    )
    assert "permission" in str(denied["items"][0]["errors"])
    source = "ID,Title\nsolo,First draft"
    body, _ = await preview(client, RESOURCE, None, source)
    await apply(client, RESOURCE, body)
    mixed = "ID,Title\nsolo,Edited\nsecond,Second draft"
    _, protected = await preview(client, RESOURCE, None, mixed)
    assert [r["outcome"] for r in protected["items"]] == ["invalid", "create"]
    assert "Resource update permission" in str(protected["items"][0]["errors"])
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:update"})
    body, planned = await preview(client, RESOURCE, None, mixed)
    assert [r["outcome"] for r in planned["items"]] == ["update", "create"]
    race, _ = await preview(client, RESOURCE, None, "ID,Title\nsecond,Different")
    await apply(client, RESOURCE, race)
    await apply(client, RESOURCE, body, status=409)
    assert (await client.get(BASE + "/solo")).json()["metadata"]["dct_title_s"] == "First draft"


async def test_default_scoped_import_can_replay_partial_success(api):
    client, _, scope, _ = await seed(api)
    source = "ID,Title\nnew-map,New map\neditor/test,Edited\nbad, "
    body, planned = await preview(client, RESOURCE, None, source, set_id=scope["set_id"])
    assert [r["outcome"] for r in planned["items"]] == ["create", "update", "invalid"]
    key = uuid4()
    saved = await apply(client, RESOURCE, body, key)
    assert saved["batch_id"] is None
    assert [r["outcome"] for r in saved["items"]] == ["created", "updated", "invalid"]
    assert saved == await apply(client, RESOURCE, body, key)
    assert (await client.get(BASE + "/new-map")).json()["set_id"] == scope["set_id"]


async def test_blank_cells_clear_existing_fields_and_omit_new_values(api):
    client, _, scope, _ = await seed(api)
    source = (
        "ID,Title,Provider,Description,Distributions,Set ID,Source ID\n"
        "editor/test,Original title,,,,,\n"
        "new-map,New map,,,,,"
    )
    body, planned = await preview(client, RESOURCE, None, source)
    existing, new = planned["items"]
    assert existing["outcome"] == "update"
    assert set(existing["clear_fields"]) == {
        "schema_provider_s",
        "dct_description_sm",
        "distributions",
    }
    assert existing["changes"]["schema_provider_s"] == {"before": "Provider", "after": None}
    assert existing["changes"]["dct_description_sm"] == {"before": ["One", "Two"], "after": None}
    assert existing["changes"]["distributions"]["before"]
    assert existing["changes"]["distributions"]["after"] == []
    assert new["outcome"] == "create" and not new["clear_fields"]
    assert new["set_id"] is None

    saved = await apply(client, RESOURCE, body)
    assert [r["outcome"] for r in saved["items"]] == ["updated", "created"]
    exported = list(csv.DictReader(io.StringIO((await client.get(RESOURCE + "/export")).text)))
    record = next(r for r in exported if r["ID"] == "editor/test")
    assert record["Set ID"] == scope["set_id"]
    assert record["Institutional Holdings"] == record["Description"] == ""
    assert "Distributions" not in record
    assert record["Index Year"] == "1900"
    assert all("__clear" not in column for column in record)
    _, repeated = await preview(client, RESOURCE, None, source)
    assert [r["outcome"] for r in repeated["items"]] == ["unchanged", "unchanged"]

    _, invalid = await preview(client, RESOURCE, None, "ID,Title\neditor/test,")
    assert invalid["items"][0]["changes"]["dct_title_s"]["after"] is None


async def test_csv_move_rechecks_access_and_set_versions_and_records_both_sides(
    api, database_engine
):
    from test_resource_sources import setup

    client, actors, old, _ = await setup(api)
    new = await create(client, source_id="Source_A")
    original, destination = old["set_id"], new["set_id"]
    staff = actors[0]
    source = f"ID,Title,Set ID,Source ID,Lock Version\neditor/test,Revised,{destination},Source_A,1"
    body, report = await preview(client, RESOURCE, None, source)
    assert report["ready"] == 1
    changes = report["items"][0]["changes"]
    assert changes["set_id"]["before"] == original
    assert changes["set_id"]["after"] == destination
    assert changes["source_id"] == {"before": "parent", "after": "Source_A"}
    assert changes["dct_title_s"]["after"] == "Revised"

    for restricted in [
        replace(staff, permissions=staff.permissions - {"resources:associate"}),
        replace(staff, set_ids=frozenset({original})),
        replace(staff, set_ids=frozenset({destination})),
    ]:
        actors[0] = restricted
        _, rejected = await preview(client, RESOURCE, None, source)
        assert rejected["ready"] == 0 and not rejected["items"][0]["changes"]
        await apply(client, RESOURCE, body, status=409)
    actors[0] = staff
    _, wrong = await preview(client, RESOURCE, None, source.replace("Source_A", "parent"))
    assert wrong["ready"] == 0 and "Source" in str(wrong["items"][0]["errors"])
    async with database_engine.begin() as db:
        await db.execute(update(sets).where(sets.c.set_id == destination).values(lock_version=2))
    await apply(client, RESOURCE, body, status=409)
    async with database_engine.begin() as db:
        assert await db.scalar(select(resources.c.set_id)) == original
        await db.execute(
            update(sets)
            .where(sets.c.set_id == original)
            .values(status="retired", deleted_at=func.now())
        )
    body, plan = await preview(client, RESOURCE, None, source, set_id=destination)
    assert plan["ready"] == 1
    key = uuid4()
    saved = await apply(client, RESOURCE, body, key)
    assert saved == await apply(client, RESOURCE, body, key)
    actors[0] = replace(staff, set_ids=frozenset({destination}))
    await apply(client, RESOURCE, body, key, status=403)
    async with database_engine.connect() as db:
        row = (await db.execute(select(resources))).mappings().one()
        assert (row["set_id"], row["lock_version"], row["dct_title_s"]) == (
            destination,
            2,
            "Revised",
        )
        audit = (
            await db.execute(
                select(activity.c.set_id, activity.c.details).where(
                    activity.c.action == "resource.associated", activity.c.correlation_id == key
                )
            )
        ).all()
        assert {r.set_id for r in audit} == {original, destination}
        assert all(
            r.details["previous_source_id"] == "parent" and r.details["source_id"] == "Source_A"
            for r in audit
        )
        assert (
            await db.scalar(
                select(func.count())
                .select_from(projection_requests)
                .where(projection_requests.c.resource_version == 2)
            )
            == 1
        )


async def test_csv_moves_blocked_by_active_jobs_or_deleted_destination(api, database_engine):
    from test_jobs import setup, submit

    client, actors = api
    job, _ = await setup(api, database_engine, count=1)
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions
        | {"resources:associate", "resources:update", "resources:import"},
    )
    dest = (await create(client))["set_id"]
    source = f"ID,Title,Set ID\nresource-0,Edited,{dest}"
    body, report = await preview(client, RESOURCE, None, source)
    assert report["ready"] == 1
    await submit(client, job)
    await apply(client, RESOURCE, body, status=409)
    _, blocked = await preview(client, RESOURCE, None, source)
    assert "active work" in str(blocked["items"][0]["errors"])
    async with database_engine.begin() as db:
        await db.execute(update(sets).where(sets.c.set_id == dest).values(deleted_at=func.now()))
    _, blocked = await preview(client, RESOURCE, None, source)
    assert blocked["ready"] == 0 and "destination" in str(blocked["items"][0]["errors"])


async def test_csv_clears_and_assigns_sets_without_routine_gates(api, database_engine):
    """(none) clears the Set, blank keeps it, and retired Sets or published state do not block."""
    client, actors, scope, _ = await seed(api)
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions | {"resources:associate", "resources:edit-published"},
    )
    target = await create(client, code="retired-county")
    async with database_engine.begin() as db:
        await db.execute(update(resources).values(publication_state="published"))
        await db.execute(
            update(sets).where(sets.c.set_id == target["set_id"]).values(status="retired")
        )
    _, kept = await preview(client, RESOURCE, None, "ID,Title,Set ID\neditor/test,Original title,")
    assert kept["items"][0]["outcome"] == "unchanged" or "set_id" not in str(
        kept["items"][0]["changes"]
    )
    source = "ID,Title,Set ID\neditor/test,Original title,(NONE)"
    body, plan = await preview(client, RESOURCE, None, source)
    row = plan["items"][0]
    assert plan["ready"] == 1, row
    assert row["changes"]["set_id"]["before"] == scope["set_id"]
    assert row["changes"]["set_id"]["after"] is None and row["set_id"] is None
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as db:
        saved = (await db.execute(select(resources))).mappings().one()
        facts = (
            (await db.execute(select(activity).where(activity.c.resource_id == "editor/test")))
            .mappings()
            .all()
        )
    assert saved["id"] == "editor/test" and saved["set_id"] is None
    assert saved["publication_state"] == "published"
    assert {(f["action"], f["set_id"]) for f in facts} >= {
        ("resource.associated", scope["set_id"]),
        ("resource.updated", None),
    }
    # A published standalone Resource can move straight into a retired Set.
    body, plan = await preview(
        client, RESOURCE, None, f"ID,Title,Set ID\neditor/test,Original title,{target['set_id']}"
    )
    assert plan["ready"] == 1, plan["items"][0]
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as db:
        assert await db.scalar(select(resources.c.set_id)) == target["set_id"]
    # Metadata is editable while moving out of a retired Set or staying in it.
    _, edit = await preview(
        client, RESOURCE, None, f"ID,Title,Set ID\neditor/test,Edited,{scope['set_id']}"
    )
    assert edit["ready"] == 1, edit["items"][0]
    _, stay = await preview(client, RESOURCE, None, "ID,Title,Set ID\neditor/test,Edited,")
    assert stay["ready"] == 1, stay["items"][0]


async def test_csv_assigns_intake_and_publishes_in_one_revision(api, database_engine):
    client, actors, scope, _ = await seed(api)
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions | {"resources:associate", "resources:edit-published"},
    )
    body, _ = await preview(client, RESOURCE, None, "ID,Title\nintake,Title")
    batch = (await apply(client, RESOURCE, body))["batch_id"]
    source = (
        "ID,Title,Set ID,Description,Language,B1G Language,Provider,License,Access Rights,"
        "Publication State,Metadata Version\n"
        f"intake,Title,{scope['set_id']},Example,eng,English,Test,https://example.org,Public,"
        "published,Aardvark"
    )
    body, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 1, plan
    await apply(client, RESOURCE, body)
    assert (await client.get(RESOURCE + "/intake/" + batch)).json()["pending"] == 0
    async with database_engine.connect() as db:
        row = (
            (await db.execute(select(resources).where(resources.c.id == "intake"))).mappings().one()
        )
        assert (row["set_id"], row["publication_state"], row["lock_version"]) == (
            scope["set_id"],
            "published",
            2,
        )


async def test_csv_clear_refused_when_caller_would_lose_access(api):
    client, actors, _, _ = await seed(api)
    colleague = replace(
        actors[0],
        actor_id="colleague",
        display_name="Colleague",
        permissions=(actors[0].permissions | {"resources:associate"}) - {"resources:intake-manage"},
    )
    actors[0] = colleague
    source = "ID,Title,Set ID\neditor/test,Original title,(none)"
    _, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 0
    assert "hide this Resource from you" in str(plan["items"][0]["errors"])
    actors[0] = replace(colleague, permissions=colleague.permissions | {"resources:intake-manage"})
    _, plan = await preview(client, RESOURCE, None, source)
    assert plan["ready"] == 1, plan["items"][0]
