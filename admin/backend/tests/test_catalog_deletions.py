from dataclasses import replace
from datetime import datetime

import pytest
from sqlalchemy import insert, select
from test_managing_sets import api as api
from test_managing_sets import create, headers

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


async def review(client, kind, ids):
    selection = {"kind": kind, "ids": ids}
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
    spec, preview = await review(client, kind, ids)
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
        queued = set(await conn.scalars(select(projection_requests.c.resource_id)))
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
    spec, _ = await review(client, "sources", ["parent"])
    await create(client, set_id="another")
    assert (
        await client.post(BASE, json={**spec, "cascade": True}, headers=headers())
    ).status_code == 409
    actors[0] = replace(actors[0], permissions=actors[0].permissions - {"resources:delete"})
    spec, preview = await review(client, "sources", ["parent"])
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
    spec, preview = await review(client, "sources", ["parent"])
    assert preview["counts"] == {"sources": 1, "sets": 1, "resources": 2}
    assert (
        await client.post(BASE, json={**spec, "cascade": True}, headers=headers())
    ).status_code == 200
    async with database_engine.connect() as conn:
        assert await conn.scalar(select(sets.c.deleted_at).where(sets.c.set_id == "one")) == earlier
    assert (await client.get("/api/v1/admin/resources/independent")).status_code == 200
