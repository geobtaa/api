"""Set metadata, occurrence-date discovery and populated migration coverage."""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from alembic import command
from conftest import alembic_config
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import DBAPIError
from test_sets import BASE, EDITOR, create, headers
from test_sets import api as api

from app.identity.actors import actor_identity
from app.sets.models import commands, set_activities, sets

pytestmark = pytest.mark.integration


async def test_set_metadata_migration_preserves_notes_tags_and_inactive(api, database_engine):
    client, _ = api
    await create(client, legacy_code="05A")
    await create(client, set_id="B")
    async with database_engine.begin() as conn:
        await conn.run_sync(
            lambda db: command.downgrade(alembic_config(db), "catalog_deletions_01")
        )
        await conn.execute(
            text("""UPDATE sets SET tags = ' maps |county|maps|  | county |local',
            status = 'inactive', admin_notes = 'Notes', description = 'Original'
            WHERE set_id = 'Synthetic_A-01'""")
        )
        await conn.execute(text("UPDATE sets SET description = 'Solo' WHERE set_id = 'B'"))
        await conn.run_sync(lambda db: command.upgrade(alembic_config(db), "head"))
        rows = (await conn.execute(select(sets).order_by(sets.c.set_id))).mappings().all()
        assert rows[0]["set_notes"] == "Former description:\nSolo"
        assert rows[0]["tags"] == []
        assert rows[1]["tags"] == ["maps", "county", "local"]
        assert rows[1]["set_notes"] == "Notes\n\nFormer description:\nOriginal"
        assert (rows[1]["code"], rows[1]["legacy_code"], rows[1]["status"]) == (
            "",
            "05A",
            "inactive",
        )
        await conn.run_sync(
            lambda db: command.downgrade(alembic_config(db), "catalog_deletions_01")
        )
        tags, desc, notes = (
            await conn.execute(
                text("SELECT tags, description, admin_notes FROM sets WHERE legacy_code='05A'")
            )
        ).one()
        assert (tags, desc) == ("maps|county|local", "")
        assert notes == "Notes\n\nFormer description:\nOriginal"
        await conn.execute(
            text("UPDATE sets SET admin_notes = repeat('X', 10000), description='y'")
        )
    with pytest.raises(DBAPIError, match="10000-character admin_notes limit"):
        async with database_engine.begin() as conn:
            await conn.run_sync(lambda db: command.upgrade(alembic_config(db), "head"))
    async with database_engine.connect() as conn:
        assert (
            await conn.scalar(text("SELECT version_num FROM alembic_version"))
            == "catalog_deletions_01"
        )
        assert await conn.scalar(text("SELECT description FROM sets LIMIT 1")) == "y"


@pytest.mark.parametrize("tags", [["x" * 129], [str(i) for i in range(51)]])
async def test_database_enforces_tag_bounds(api, database_engine, tags):
    client, _ = api
    await create(client)
    with pytest.raises(DBAPIError, match="set_tags_bound"):
        async with database_engine.begin() as conn:
            await conn.execute(update(sets).values(tags=tags))


async def test_dates_filter_sort_pagination_and_scope(api, database_engine):
    client, actors = api
    async with database_engine.begin() as conn:
        actor_id = await actor_identity(conn, EDITOR)
        for name, code, status, day in [
            ("a", "C", "active", 2),
            ("b", "a", "inactive", 3),
            ("empty", "B", "active", 1),
        ]:
            await conn.execute(
                insert(sets).values(
                    set_id=name,
                    source_id="parent",
                    title="Tie",
                    code=code,
                    status=status,
                    updated_at=datetime(2025, 1, day, tzinfo=UTC),
                    tags=["a|b"],
                    created_by_actor_id=actor_id,
                    updated_by_actor_id=actor_id,
                )
            )
        for name, kind, day in [
            ("a", "review", 2),
            ("b", "review", 4),
            ("a", "other", 6),
            ("b", "harvest", 1),
        ]:
            await conn.execute(
                insert(set_activities).values(
                    set_id=name,
                    date=date(2024, 3, day),
                    activity_type=kind,
                    created_at=datetime(2025, 1, 10 - day, tzinfo=UTC),
                )
            )

    async def browse(**params):
        response = await client.get(BASE, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    blank = (await client.get(BASE + "/empty")).json()
    assert all(blank[name] is None for name in ("last_activity", "last_reviewed", "last_harvested"))
    a = (await client.get(BASE + "/a")).json()
    assert (a["last_activity"], a["last_reviewed"], a["last_harvested"]) == (
        "2024-03-06",
        "2024-03-02",
        None,
    )
    for sort, order in [
        ("last_reviewed", ["b", "a", "empty"]),
        ("last_activity", ["a", "b", "empty"]),
        ("last_harvested", ["b", "a", "empty"]),
        ("title", ["a", "b", "empty"]),
        ("code", ["a", "empty", "b"]),
        ("status", ["b", "a", "empty"]),
        ("updated_at", ["b", "a", "empty"]),
    ]:
        result = await browse(sort=sort, direction="desc", tag="a|b")
        assert [row["set_id"] for row in result["items"]] == order
    for field, bound, match in [
        ("last_reviewed", "2024-03-02", "a"),
        ("last_harvested", "2024-03-01", "b"),
        ("last_activity", "2024-03-06", "a"),
    ]:
        result = await browse(**{field + "_from": bound, field + "_to": bound}, tag="a|b")
        assert result["total"] == 1 and result["items"][0]["set_id"] == match
    page = await browse(sort="last_reviewed", limit=1, offset=1)
    assert page["total"] == 3 and page["items"][0]["set_id"] == "b"
    async with database_engine.begin() as conn:
        await conn.execute(
            update(sets).where(sets.c.set_id == "b").values(deleted_at=datetime.now(UTC))
        )
    assert (await browse(tag="a|b", status="all"))["total"] == 2
    assert (await browse(last_reviewed_from="2024-03-04"))["total"] == 0
    assert (await browse(tag="a"))["total"] == 0
    actors[0] = replace(EDITOR, set_ids=frozenset({"empty"}))
    assert (await browse(last_reviewed_from="2024-01-01"))["total"] == 0
    assert (await client.get(BASE, params={"sort": "source_title"})).status_code == 422
    assert (await client.get(BASE, params={"direction": "up"})).status_code == 422


@pytest.mark.parametrize("method", ["POST", "PATCH"])
async def test_pre_rename_receipt_returns_saved_notes(api, database_engine, method):
    client, _ = api
    key = headers()
    body = {"code": "M01", "set_notes": "Original notes", "tags": ["maps"]}
    if method == "POST":
        path = BASE
        body.update(title="Original", source_id="parent")
    else:
        path = BASE + "/" + (await create(client))["set_id"]
        body.update(lock_version=1)
    saved = await client.request(method, path, headers=key, json=body)
    assert saved.status_code in (200, 201)
    snapshot = saved.json()
    snapshot["admin_notes"] = snapshot.pop("set_notes")
    body["admin_notes"] = body.pop("set_notes")
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    async with database_engine.begin() as conn:
        await conn.execute(
            update(commands)
            .where(commands.c.idempotency_key == key["Idempotency-Key"])
            .values(response=snapshot, request_hash=digest.hexdigest())
        )
        await conn.execute(update(sets).values(set_notes="Later edit"))
    replay = await client.request(method, path, headers=key, json=body)
    assert replay.status_code == saved.status_code
    assert replay.json() == saved.json()
    fresh = await client.request(method, path, headers=headers(), json=body)
    assert fresh.status_code == 422


@pytest.mark.parametrize("legacy_body", [False, True])
async def test_pre_metadata_receipt_replays_original_version(api, database_engine, legacy_body):
    client, _ = api
    key = headers()
    body = {"title": "Original", "source_id": "parent"}
    original = (await client.post(BASE, headers=key, json=body)).json()
    old = {
        k: v
        for k, v in original.items()
        if k
        not in {
            "source_title",
            "last_activity",
            "last_reviewed",
            "last_harvested",
            "code",
        }
    }
    historic_tag = "x" * 129 if legacy_body else "old"
    old["admin_notes"] = old.pop("set_notes")
    old.update(tags=f"maps| maps |{historic_tag}", description="Former")
    if legacy_body:
        body.update(description="Former", tags=old["tags"])
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    async with database_engine.begin() as conn:
        await conn.execute(update(commands).values(response=old, request_hash=digest.hexdigest()))
    path = BASE + "/" + original["set_id"]
    assert (
        await client.patch(path, headers=headers(), json={"lock_version": 1, "code": "new"})
    ).status_code == 200
    assert (
        await client.post(
            path + "/activities",
            headers=headers(),
            json={"activity_type": "review", "date": "2025-04-07"},
        )
    ).status_code == 201
    replay = await client.post(BASE, headers=key, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.json() == {**original, "tags": ["maps", historic_tag]}


async def test_catalog_changes_preserve_free_text_workflow(api, database_engine):
    client, _ = api
    item = await create(client, workflow_catalog_id="template_csv")
    assert item["workflow_entry"]["label"] == "Submitted spreadsheet"
    assert item["workflow"] == ""
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(workflow="Legacy acquisition label"))
    path = BASE + "/" + item["set_id"]
    unknown = await client.patch(
        path, headers=headers(), json={"lock_version": 1, "workflow_catalog_id": "unknown"}
    )
    assert unknown.status_code == 422
    cleared = await client.patch(
        path, headers=headers(), json={"lock_version": 1, "workflow_catalog_id": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["workflow_entry"] is None
    assert cleared.json()["workflow"] == "Legacy acquisition label"
