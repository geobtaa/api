"""Run routine catalog work with the actual local staff role, without administrator grants."""

import csv
import io
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from test_group_membership import snapshot
from test_group_publication import SOURCE as PUBLICATION
from test_group_publication import command, fixture
from test_jobs import resolver, setup, submit
from test_managing_sets import create, headers
from test_resources import BASE
from test_resources import api as api
from test_staff_csv import RESOURCE, SET, SOURCE, apply, preview
from test_workflows import activate, process

from app.identity.actors import actor_identity
from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS
from app.jobs import worker
from app.resources.models import resources
from app.sets.membership import busy_resources
from app.sets.models import sets

pytestmark = pytest.mark.integration
ADMIN = "/api/v1/admin"
ASSETS = ADMIN + "/assets"
MANIFEST = ASSETS + "/manifests"


def staff(actors, scope=None):
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS, set_ids=scope)
    return actors[0]


@pytest.mark.parametrize("destination", ["standalone", "retired", "deleted", "revoked"])
async def test_catalog_manifest_from_personal_inbox(api, database_engine, monkeypatch, destination):
    client, actors = api
    monkeypatch.setenv("ASSET_MANIFEST_ENABLED", "true")
    monkeypatch.setenv("ASSET_DELIVERY_BASE", "https://example.test/files")
    monkeypatch.setenv("ASSET_WRITE_SETS", "obsolete")
    staff(actors)
    await create(client, set_id="maps")
    rid = "file-map"
    sid = None if destination == "standalone" else "maps"
    assert (
        await client.post(BASE, json={"id": rid, "set_id": sid}, headers=headers())
    ).status_code == 201
    actor = staff(actors, frozenset({"maps"}))
    key = uuid4()
    async with database_engine.begin() as conn:
        if destination == "retired":
            await conn.execute(update(sets).values(status="retired"))
        else:
            await conn.execute(update(sets).values(deleted_at=func.now()))
        owner = await actor_identity(conn, actor)
        await conn.execute(
            text(
                "INSERT INTO managed_assets(asset_id,title,inbox_owner_id) "
                "VALUES (:id,'Map',:owner)"
            ),
            {"id": key, "owner": owner},
        )
        await conn.execute(
            text("""INSERT INTO asset_versions(version_id,asset_id,filename,
          checksums,integrity,original_url)
          VALUES (:id,:id,'map.txt','{}','verified','https://example.org/map.txt')"""),
            {"id": key},
        )
    opts = (await client.get(ASSETS + "/options")).json()
    assert opts["manifest"] and opts["download_results"]
    assert (await client.get(ADMIN + "/jobs")).status_code == 403
    header = "file_key,resource_id,reference_type\n"
    good = f"{key},{rid},download\n"
    bad = f"{uuid4()},unavailable,download\n"

    async def check(content):
        response = await client.post(
            MANIFEST + "/preview", json={"csv": content}, headers=headers()
        )
        assert response.status_code == 200, response.text
        return {"csv": content, "preview_hash": response.json()["preview_hash"]}

    invalid = await check(header + bad)
    assert (await client.post(MANIFEST, json=invalid, headers=headers())).status_code == 422
    if sid:
        actors[0] = replace(actor, set_ids=frozenset())
        denied = await check(header + good)
        assert (await client.post(MANIFEST, json=denied, headers=headers())).status_code == 422
        actors[0] = actor
    payload = await check(header + bad + good)
    receipt = headers()
    result = await client.post(MANIFEST, json=payload, headers=receipt)
    assert result.status_code == 200, result.text
    assert (await client.post(MANIFEST, json=payload, headers=receipt)).json() == result.json()
    url = MANIFEST + "/" + result.json()["batch_id"]
    async with database_engine.begin() as conn:
        assert await busy_resources(conn, [rid]) == {rid}
    if destination == "revoked":
        actors[0] = replace(actor, permissions=actor.permissions - {"assets:manage"})
    assert not await worker.step(
        database_engine, *await worker.claim(database_engine), resolver(actors)
    )
    actors[0] = actor
    async with database_engine.begin() as conn:
        assert not await busy_resources(conn, [rid])
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM lifecycle_activity_entries "
                    "WHERE action='assets.completed'"
                )
            )
            == 1
        )
        assert await conn.scalar(text("SELECT count(*) FROM resource_assets")) == int(
            destination != "revoked"
        )
    result = await client.get(url)
    assert result.status_code == 200, result.text
    rows = result.json()["rows"]
    assert [(r["row"], r["disposition"]) for r in rows] == [
        (1, "excluded"),
        (2, "rejected" if destination == "revoked" else "applied"),
    ]
    assert rows[0]["error"] and (await client.get(url + "?download=true")).status_code == 200
    actors[0] = replace(actor, actor_id="another-staff-member")
    assert (await client.get(url + "?download=true")).status_code == 404
    if sid:
        actors[0] = replace(actor, set_ids=frozenset())
        assert (await client.get(url)).status_code == 404


async def test_catalog_staff_workflow_roles(api):
    client, actors = api
    staff(actors)
    await create(client, set_id="maps")
    actor = staff(actors, frozenset({"maps"}))
    catalog = ADMIN + "/workflow-catalog"
    assert (await client.get(catalog)).status_code == 200
    assert (await client.get(catalog + "/management")).status_code == 403
    assert (
        await client.post(
            catalog, json={"workflow_id": "global", "label": "Global"}, headers=headers()
        )
    ).status_code == 403
    path = ADMIN + "/workflows"
    body = {"title": "Map review", "set_id": "maps", "processes": [process()]}
    result = await client.post(path, json=body, headers=headers())
    assert result.status_code == 201, result.text
    item = result.json()
    draft = await client.put(
        path + "/" + item["workflow_id"] + "/draft",
        json={"lock_version": 1, "processes": [process(1, "validate")]},
        headers=headers(),
    )
    assert draft.status_code == 200, draft.text
    actors[0] = replace(actor, set_ids=frozenset())
    assert (await activate(client, draft.json())).status_code == 404
    actors[0] = actor
    assert (await activate(client, draft.json())).status_code == 200


async def test_retired_metadata_and_standalone_representative(api, database_engine):
    client, actors = api
    staff(actors)
    await create(client, set_id="maps")
    path = ADMIN + "/sets/maps"
    assert (await client.post(BASE, json={"id": "solo"}, headers=headers())).status_code == 201
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(status="retired"))
    for version, rid in enumerate(["solo", None], 1):
        result = await client.put(
            path + "/representative",
            json={"resource_id": rid, "lock_version": version},
            headers=headers(),
        )
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "retired"
    for endpoint, identifier in [(SET, "set_id\nmaps"), (SOURCE, "source_id\nparent")]:
        name, value = identifier.splitlines()
        source = f"{name},title\n{value},Edited title\n"
        body, plan = await preview(client, endpoint, "update", source)
        assert plan["ready"] == 1
        key = uuid4()
        updated = await apply(client, endpoint, body, key)
        assert updated == await apply(client, endpoint, body, key)
        await apply(client, endpoint, body, status=409)
        _, stale = await preview(
            client, endpoint, "update", f"{name},title,lock_version\n{value},Stale,1"
        )
        assert stale["ready"] == 0
    assert (await client.get(path)).json()["status"] == "retired"
    async with database_engine.connect() as conn:
        assert (await conn.execute(select(resources.c.id, resources.c.set_id))).one() == (
            "solo",
            None,
        )


async def test_mixed_resource_import_and_distribution_groups(api, database_engine):
    client, actors = api
    staff(actors)
    for sid in ("one", "two", "private"):
        await create(client, set_id=sid)
    staff(actors, frozenset({"one", "two"}))
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).where(sets.c.set_id == "two").values(status="retired"))
    source = "ID,Title,Set ID\na,First,one\nb,Second,two\nc,Third,\nd,Hidden,private"
    body, plan = await preview(client, RESOURCE, "upsert", source)
    assert plan["ready"] == 3 and plan["items"][3]["errors"], plan
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).where(sets.c.set_id == "two").values(lock_version=2))
    await apply(client, RESOURCE, body, status=409)
    body, _ = await preview(client, RESOURCE, "upsert", source)
    key = uuid4()
    applied = await apply(client, RESOURCE, body, key)
    assert applied == await apply(client, RESOURCE, body, key)
    async with database_engine.connect() as conn:
        assert dict((await conn.execute(select(resources.c.id, resources.c.set_id))).all()) == {
            "a": "one",
            "b": "two",
            "c": None,
        }
    heading = "friendlier_id,reference_type,distribution_url\n"
    csv_text = heading + "b,download,https://example.test/b\n,download,https://example.test/unknown"
    body, plan = await preview(client, RESOURCE, "add_links", csv_text, set_id="two")
    assert plan["ready"] == 1 and "friendlier_id" in str(plan["items"][1]["errors"])
    await apply(client, RESOURCE, body)
    csv_text = (
        heading
        + "a,download,https://example.test/a\nb,download,https://example.test/new\nb,invalid,https://example.test/no"
    )
    body, plan = await preview(client, RESOURCE, "replace_links", csv_text)
    assert plan["ready"] == 1 and plan["items"][1]["errors"]
    await apply(client, RESOURCE, body)
    async with database_engine.connect() as conn:
        assert sorted(await conn.scalars(text("SELECT url FROM resource_distributions"))) == [
            "https://example.test/a",
            "https://example.test/b",
        ]


async def test_large_exclusion_reports_are_complete_scoped_and_replayable(api, database_engine):
    client, actors = api
    _, scope = await setup(api, database_engine, 202)
    original = staff(actors)
    url = ADMIN + "/sets/" + scope["set_id"] + "/publication"
    payload = await command(client, url, "published")
    key = headers()
    result = await client.put(url, json=payload, headers=key)
    published = result.json()
    assert published["incomplete"] == 202 and len(published["incomplete_resources"]) == 10
    assert (await client.put(url, json=payload, headers=key)).json() == published
    path = await snapshot(client, {})
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(lock_version=2))
    key = headers()
    payload = {"target_set_id": None}
    moved = (await client.put(path, json=payload, headers=key)).json()
    assert moved["excluded"] == 202 and len(moved["exclusions"]) == 10
    assert (await client.put(path, json=payload, headers=key)).json() == moved
    for report in (moved, published):
        url = report["report_url"]
        response = await client.get(url)
        assert response.status_code == 200, response.text
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == 202 and all(r["reason_and_next_step"] for r in rows)
        assert {r["resource_id"] for r in rows} == {f"resource-{i}" for i in range(202)}
        actors[0] = replace(original, actor_id="unrelated")
        assert (await client.get(url)).status_code == 404
        actors[0] = replace(original, set_ids=frozenset())
        assert (await client.get(url)).status_code == 404
        actors[0] = original


async def test_source_publication_follows_current_scope_including_deleted_managers(
    api, database_engine
):
    client, actors, _, rid = await fixture(api, database_engine, 3)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(sets).where(sets.c.set_id == "second").values(deleted_at=func.now())
        )
    original = staff(actors, frozenset({"second"}))
    allowed = await command(client, PUBLICATION, "published")
    staff(actors, frozenset())
    assert (await client.get(PUBLICATION)).json()["counts"] == {}
    assert (await client.put(PUBLICATION, json=allowed, headers=headers())).status_code == 409
    actors[0] = original
    result = await client.put(PUBLICATION, json=allowed, headers=headers())
    assert result.json()["changed"] == 2, result.text
    async with database_engine.connect() as conn:
        assert (
            await conn.scalar(select(resources.c.publication_state).where(resources.c.id == rid))
            == "draft"
        )


async def test_validation_never_locks_reassignment(api, database_engine):
    client, actors = api
    body, scope = await setup(api, database_engine, 12)
    await submit(client, body)
    lease = await worker.claim(database_engine)
    assert await worker.step(database_engine, *lease, resolver(actors))
    staff(actors)
    result = await client.put(
        BASE + "/resource-0/set",
        json={"source_set_id": scope["set_id"], "target_set_id": None, "resource_version": 1},
        headers=headers(),
    )
    assert result.status_code == 200, result.text
    path = await snapshot(client, {})
    moved = await client.put(path, json={"target_set_id": None}, headers=headers())
    assert moved.json()["changed"] == 11 and moved.json()["excluded"] == 0
