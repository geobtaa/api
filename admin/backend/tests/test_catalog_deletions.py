import asyncio
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, text, update
from test_managing_sets import api as api
from test_managing_sets import create, headers
from test_work import task

from app.assets.service import WRITE
from app.identity.actors import actor_identity
from app.resources.models import projection_requests, resources
from app.sets.models import sets
from app.sources.models import sources

BASE = "/api/v1/admin/catalog-deletions"


async def setup_tree(client, actors, engine):
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions
        | {
            "sources:create",
            "sources:delete",
            "sets:delete",
            "resources:read",
            "resources:delete",
        },
    )
    for name in ["one", "two"]:
        await create(client, set_id=name)
    async with engine.begin() as conn:
        actor_id = await actor_identity(conn, actors[0])
        for rid, owner in [("first/record", "one"), ("second", "two"), ("independent", None)]:
            await conn.execute(
                insert(resources).values(
                    id=rid,
                    set_id=owner,
                    publication_state="published" if owner else "draft",
                    dct_title_s=rid,
                    created_by_actor_id=actor_id,
                )
            )


async def review(client, kind, ids, *, cascade=False):
    selection = {"kind": kind, "ids": ids, "cascade": cascade}
    preview = await client.post(BASE + "/preview", json=selection)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    return {**selection, "preview_hash": body["preview_hash"]}, body


@pytest.mark.parametrize(
    "kind,cascade,expected",
    [
        ("sources", False, (1, 0, 0)),
        ("sources", True, (1, 2, 2)),
        ("sets", False, (0, 2, 0)),
        ("sets", True, (0, 2, 2)),
        ("resources", False, (0, 0, 2)),
    ],
)
async def test_single_batch_and_cascade(api, database_engine, kind, cascade, expected):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    ids = {"sources": ["parent"], "sets": ["one", "two"], "resources": ["first/record", "second"]}[
        kind
    ]
    spec, preview = await review(client, kind, ids, cascade=cascade)
    assert preview["counts"] == {
        "sources": int(kind == "sources"),
        "sets": 2 if kind != "resources" else 0,
        "resources": 2,
    }
    key = headers()
    spec["cascade"] = cascade
    deleted = await client.post(BASE, json=spec, headers=key)
    assert deleted.status_code == 200, deleted.text
    assert (await client.post(BASE, json=spec, headers=key)).json() == deleted.json()
    assert tuple(deleted.json()["counts"].values()) == expected
    if kind in {"sources", "sets"}:
        csv = (
            "source_id,title\nparent,Replacement"
            if kind == "sources"
            else "set_id,source_id,title\none,parent,Replacement"
        )
        response = await client.post(
            f"/api/v1/admin/{kind}/csv/preview",
            headers=headers(),
            json={"mode": "create", "csv": csv},
        )
        assert response.status_code == 200, response.text
        assert response.json()["ready"] == 0
        assert "unavailable" in str(response.json()["items"][0]["errors"])
    stamp = datetime.fromisoformat(deleted.json()["deleted_at"])
    assert stamp.tzinfo
    async with database_engine.connect() as conn:
        for table, n in zip([sources, sets, resources], expected, strict=True):
            values = (await conn.scalars(select(table.c.deleted_at))).all()
            assert values.count(stamp) == n
            assert all(v in (stamp, None) for v in values)
        queued = set(
            await conn.scalars(
                select(projection_requests.c.resource_id).where(
                    projection_requests.c.resource_version > 1
                )
            )
        )
        assert queued == ({"first/record", "second"} if expected[2] else set())
        first = (
            (await conn.execute(select(resources).where(resources.c.id == "first/record")))
            .mappings()
            .one()
        )
        assert first["dct_title_s"] == "first/record"
        assert first["publication_state"] == ("unpublished" if expected[2] else "published")
    for name, remaining in zip(
        ("sources", "sets", "resources"),
        (1 - expected[0], 2 - expected[1], 3 - expected[2]),
        strict=True,
    ):
        page = await client.get("/api/v1/admin/" + name)
        assert page.json()["total"] == remaining
    assert (await client.get("/api/v1/admin/sets/one")).status_code == (404 if expected[1] else 200)
    assert (await client.get("/api/v1/admin/resources/second")).status_code == (
        404 if expected[2] else 200
    )


async def test_changed_children_scope_and_permissions(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    spec, _ = await review(client, "sources", ["parent"], cascade=True)
    await create(client, set_id="another")
    assert (
        await client.post(BASE, json={**spec, "cascade": True}, headers=headers())
    ).status_code == 409
    actors[0] = replace(actors[0], permissions=actors[0].permissions - {"resources:delete"})
    spec, preview = await review(client, "sources", ["parent"], cascade=True)
    assert not preview["can_cascade"]
    assert (
        await client.post(BASE, json={**spec, "cascade": True}, headers=headers())
    ).status_code == 403
    actors[0] = replace(actors[0], set_ids=frozenset({"one"}))
    assert (
        await client.post(BASE + "/preview", json={"kind": "sets", "ids": ["one", "two"]})
    ).status_code == 404
    assert (
        await client.post(BASE + "/preview", json={"kind": "sources", "ids": ["parent"]})
    ).status_code == 403
    assert (await client.get("/api/v1/admin/sets/one")).json()["resource_count"] == 1


async def test_source_cascade_preserves_previous_timestamps_and_ignores_representatives(
    api, database_engine
):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    # A representative points to a Resource but does not own it.
    async with database_engine.begin() as conn:
        await conn.execute(
            sets.update().where(sets.c.set_id == "one").values(represented_by_id="independent")
        )
    spec, preview = await review(client, "sets", ["one"])
    assert preview["counts"]["resources"] == 1
    result = await client.post(BASE, json={**spec, "cascade": False}, headers=headers())
    assert result.status_code == 200
    earlier = datetime.fromisoformat(result.json()["deleted_at"])
    assert (await client.get("/api/v1/admin/resources/second")).json()["set_deleted"] is False
    kept = (await client.get("/api/v1/admin/resources")).json()["items"]
    assert next(row for row in kept if row["id"] == "first/record")["set_deleted"] is True
    spec, preview = await review(client, "sources", ["parent"], cascade=True)
    assert preview["counts"] == {"sources": 1, "sets": 1, "resources": 2}
    assert (
        await client.post(BASE, json={**spec, "cascade": True}, headers=headers())
    ).status_code == 200
    async with database_engine.connect() as conn:
        assert await conn.scalar(select(sets.c.deleted_at).where(sets.c.set_id == "one")) == earlier
    assert (await client.get("/api/v1/admin/resources/independent")).status_code == 200


async def test_parent_only_checks_counts_without_locking_children(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    parent_only, _ = await review(client, "sets", ["two"])
    cascade, _ = await review(client, "sets", ["two"], cascade=True)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == "second")
            .values(dct_title_s="Corrected title", lock_version=resources.c.lock_version + 1)
        )
    stale = await client.post(BASE, json=cascade, headers=headers())
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_preview"
    async with database_engine.begin() as conn:
        await conn.execute(
            select(resources.c.id).where(resources.c.id == "second").with_for_update()
        )
        async with asyncio.timeout(5):
            result = await client.post(BASE, json=parent_only, headers=headers())
    assert result.status_code == 200, result.text
    assert (await client.get("/api/v1/admin/resources/second")).json()["set_deleted"]


async def test_parent_only_still_checks_displayed_counts(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    spec, _ = await review(client, "sources", ["parent"])
    await create(client, set_id="third")
    response = await client.post(BASE, json=spec, headers=headers())
    assert response.status_code == 409 and response.json()["detail"]["code"] == "stale_preview"


async def test_open_tasks_block_only_modes_that_delete_their_set(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    actors[0] = replace(
        actors[0], permissions=actors[0].permissions | {"tasks:create", "tasks:read"}
    )
    prior, _ = await review(client, "sources", ["parent"], cascade=True)
    item = await task(client, {"set_id": "two"})
    for kind, ids, cascade in [
        ("sets", ["one", "two"], False),
        ("sets", ["two"], True),
        ("sources", ["parent"], True),
    ]:
        spec, preview = await review(client, kind, ids, cascade=cascade)
        assert preview["sets_with_open_tasks"] == ["two"]
        response = await client.post(BASE, json=spec, headers=headers())
        assert response.status_code == 409 and response.json()["detail"]["code"] == "open_tasks"
    assert (await client.post(BASE, json=prior, headers=headers())).status_code == 409
    spec, preview = await review(client, "sources", ["parent"])
    assert not preview["sets_with_open_tasks"]
    assert (await client.post(BASE, json=spec, headers=headers())).status_code == 200
    assert (await client.get("/api/v1/admin/tasks/" + item["task_id"])).status_code == 200


async def test_resource_can_leave_deleted_retired_set(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:associate"})
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).where(sets.c.set_id == "two").values(status="retired"))
    path = "/api/v1/admin/resources/second"
    # A retired Set no longer blocks routine reassignment.
    assert (await client.get(path)).json()["can_associate"]
    spec, _ = await review(client, "sets", ["two"])
    assert (await client.post(BASE, json=spec, headers=headers())).status_code == 200
    assert (await client.get(path)).json()["can_associate"]
    command = dict(
        source_set_id="two",
        target_set_id="one",
        resource_version=1,
        confirmed=True,
        reason="Move retained record",
    )
    response = await client.put(path + "/set", headers=headers(), json=command)
    assert response.status_code == 200, response.text
    reverse = dict(command, source_set_id="one", target_set_id="two", resource_version=2)
    assert (await client.put(path + "/set", headers=headers(), json=reverse)).status_code == 404


async def test_inbox_files_can_leave_deleted_set(api, database_engine, monkeypatch):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    actors[0] = replace(
        actors[0], permissions=actors[0].permissions | WRITE | {"resources:edit-published"}
    )
    monkeypatch.setenv("ASSET_WRITE_SETS", "one,two")
    files = [uuid4(), uuid4()]
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(status="active"))
        for aid in files:
            await conn.execute(
                text("INSERT INTO managed_assets(asset_id,title,set_id) VALUES (:id,'Map','one')"),
                {"id": aid},
            )
            await conn.execute(
                text("""INSERT INTO asset_versions
              (version_id,asset_id,filename,checksums,integrity,original_url)
              VALUES (:version,:id,'map.jpg','{}','verified','https://example.org/map.jpg')"""),
                {"version": uuid4(), "id": aid},
            )
    spec, _ = await review(client, "sets", ["one"])
    assert (await client.post(BASE, json=spec, headers=headers())).status_code == 200
    assets = "/api/v1/admin/assets"
    options = (await client.get(assets + "/options")).json()
    assert options["deleted_inbox_set_ids"] == ["one"]
    assert [item["set_id"] for item in options["sets"]] == ["two"]
    body = dict(title="Map", revision=1)
    file_path = f"{assets}/{files[0]}"
    for invalid in ({}, {"resource_id": "first/record"}):
        assert (
            await client.patch(file_path, headers=headers(), json=body | invalid)
        ).status_code == 409
    monkeypatch.setenv("ASSET_WRITE_SETS", "two")
    assert (
        await client.patch(file_path, headers=headers(), json=body | {"remove": True})
    ).status_code == 403
    monkeypatch.setenv("ASSET_WRITE_SETS", "one,two")
    for aid, action in zip(files, [{"resource_id": "second"}, {"remove": True}], strict=True):
        res = await client.patch(f"{assets}/{aid}", headers=headers(), json=body | action)
        assert res.status_code == 200, res.text
    assert (await client.get(assets, params={"inbox": True})).json()["total"] == 0
    assert (await client.get(assets, params={"resource_id": "second"})).json()["total"] == 1


async def test_delete_all_matches_uses_exact_snapshot_and_replays(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    async with database_engine.begin() as conn:
        actor_id = await actor_identity(conn, actors[0])
        await conn.execute(
            insert(resources),
            [
                {
                    "id": f"extra-{i}",
                    "set_id": "one",
                    "dct_title_s": "Extra",
                    "created_by_actor_id": actor_id,
                }
                for i in range(195)
            ],
        )
    saved = await client.post("/api/v1/admin/resources/selections", headers=headers(), json={})
    assert saved.json()["total"] == 198
    scope = {"kind": "resources", "selection_id": saved.json()["selection_id"], "cascade": False}
    async with database_engine.begin() as conn:
        await conn.execute(
            insert(resources).values(
                id="later", set_id="one", dct_title_s="Later", created_by_actor_id=actor_id
            )
        )
    preview = await client.post(BASE + "/preview", json=scope)
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"]["resources"] == 198
    assert not preview.json()["can_cascade"]
    command = {**scope, "preview_hash": preview.json()["preview_hash"]}
    invalid = await client.post(BASE, json={**command, "preview_hash": "0" * 64}, headers=headers())
    assert invalid.status_code == 409
    key = headers()
    deleted = await client.post(BASE, json=command, headers=key)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["counts"]["resources"] == 198
    assert (await client.post(BASE, json=command, headers=key)).json() == deleted.json()
    async with database_engine.connect() as conn:
        remaining = await conn.scalars(
            select(resources.c.id).where(resources.c.deleted_at.is_(None))
        )
        assert list(remaining) == ["later"]
        assert (
            await conn.scalar(
                select(resources.c.publication_state).where(resources.c.id == "second")
            )
            == "unpublished"
        )
        queued = await conn.scalars(select(projection_requests.c.resource_id))
        assert len(set(queued)) == 198


async def test_selection_deletion_rechecks_access_and_versions(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    saved = await client.post("/api/v1/admin/resources/selections", headers=headers(), json={})
    scope = {"kind": "resources", "selection_id": saved.json()["selection_id"], "cascade": False}
    preview = await client.post(BASE + "/preview", json=scope)
    command = {**scope, "preview_hash": preview.json()["preview_hash"]}
    for invalid in [
        dict(ids=["second"]),
        dict(kind="sets"),
        dict(cascade=True),
        dict(selection_id=None),
    ]:
        assert (await client.post(BASE + "/preview", json=scope | invalid)).status_code == 422
    staff = actors[0]
    for actor, status in [
        (replace(staff, actor_id="someone-else"), 404),
        (replace(staff, set_ids=frozenset({"one"})), 404),
        (replace(staff, permissions=staff.permissions - {"resources:delete"}), 403),
    ]:
        actors[0] = actor
        assert (await client.post(BASE + "/preview", json=scope)).status_code == status
        assert (await client.post(BASE, json=command, headers=headers())).status_code == status
    actors[0] = staff
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "second").values(lock_version=2)
        )
    for path, body in [(BASE, command), (BASE + "/preview", scope)]:
        result = await client.post(path, json=body, headers=headers())
        assert result.status_code == 409 and result.json()["detail"]["code"] == "stale_selection"
    assert (await client.get("/api/v1/admin/resources")).json()["total"] == 3


async def test_saved_deletion_rejects_empty_or_reassigned_selection(api, database_engine):
    client, actors = api
    await setup_tree(client, actors, database_engine)
    path = "/api/v1/admin/resources/selections"
    empty = await client.post(path, headers=headers(), json={"q": "no matches"})
    scope = {"kind": "resources", "selection_id": empty.json()["selection_id"]}
    assert (await client.post(BASE + "/preview", json=scope)).status_code == 422

    saved = await client.post(path, headers=headers(), json={})
    scope["selection_id"] = saved.json()["selection_id"]
    preview = await client.post(BASE + "/preview", json=scope)
    # Simulate a changed assignment even if the saved version still matches.
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).where(resources.c.id == "second").values(set_id="one"))
    command = {**scope, "cascade": False, "preview_hash": preview.json()["preview_hash"]}
    result = await client.post(BASE, json=command, headers=headers())
    assert result.status_code == 409 and result.json()["detail"]["code"] == "stale_selection"
    assert (await client.get("/api/v1/admin/resources")).json()["total"] == 3
