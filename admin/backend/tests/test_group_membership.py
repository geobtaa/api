from dataclasses import replace

import pytest
from sqlalchemy import func, select, update
from test_group_publication import api as api
from test_group_publication import fixture
from test_managing_sets import create, headers
from test_resources import BASE

from app.activity import activity
from app.resources.models import projection_requests, resources
from app.sets.models import sets

pytestmark = pytest.mark.integration


async def snapshot(client, body):
    saved = await client.post(BASE + "/selections", headers=headers(), json=body)
    assert saved.status_code == 201, saved.text
    return BASE + "/selections/" + saved.json()["selection_id"] + "/set"


async def test_selection_reassigns_clears_and_reports_exclusions(api, database_engine):
    client, actors, _, rid = await fixture(api, database_engine, 6)
    staff = replace(actors[0], permissions=actors[0].permissions | {"resources:associate"})
    actors[0] = staff
    await create(client, set_id="destination")
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "map-1").values(publication_state="published")
        )
        await conn.execute(update(resources).where(resources.c.id == "map-2").values(set_id=None))
        await conn.execute(
            update(sets).where(sets.c.set_id == "destination").values(status="retired")
        )
    url = await snapshot(client, {"q": "map-"})
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == "map-3")
            .values(lock_version=resources.c.lock_version + 1)
        )
    actors[0] = replace(staff, permissions=staff.permissions - {"resources:associate"})
    assert (
        await client.put(url, headers=headers(), json={"target_set_id": "destination"})
    ).status_code == 403
    actors[0] = staff
    assert (
        await client.put(url, headers=headers(), json={"target_set_id": "missing"})
    ).status_code == 404
    key = headers()
    for _ in range(2):
        result = await client.put(url, headers=key, json={"target_set_id": "destination"})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["changed"] == 4 and body["unchanged"] == 0 and body["excluded"] == 1
        assert body["exclusions"] == [
            {
                "resource_id": "map-3",
                "reason": "Changed since the selection was saved. Select this Resource again.",
            }
        ]
    async with database_engine.connect() as conn:
        moved = dict(
            (await conn.execute(select(resources.c.id, resources.c.set_id))).tuples().all()
        )
        assert moved == {
            rid: moved[rid],
            "map-1": "destination",
            "map-2": "destination",
            "map-3": "second",
            "map-4": "destination",
            "map-5": "destination",
        }
        facts = (
            (await conn.execute(select(activity).where(activity.c.action == "resource.associated")))
            .mappings()
            .all()
        )
        # Standalone map-2 records only the destination; the others record both Sets.
        assert len(facts) == 7 and all(f["resource_id"] for f in facts)
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(projection_requests)
                .where(projection_requests.c.resource_id == "map-1")
            )
            >= 1
        )
        assert (
            await conn.scalar(
                select(resources.c.publication_state).where(resources.c.id == "map-1")
            )
            == "published"
        )
    # Clearing the Set makes the selected Resources standalone without changing their IDs.
    clear = await snapshot(client, {"ids": [rid, "map-1"]})
    result = await client.put(clear, headers=headers(), json={"target_set_id": None})
    assert result.status_code == 200, result.text
    assert result.json() == {
        "target_set_id": None,
        "changed": 2,
        "unchanged": 0,
        "excluded": 0,
        "exclusion_reasons": {},
        "exclusions": [],
    }
    async with database_engine.connect() as conn:
        assert set(
            await conn.scalars(select(resources.c.id).where(resources.c.set_id.is_(None)))
        ) == {rid, "map-1"}
    again = await client.put(clear, headers=headers(), json={"target_set_id": None})
    assert again.json()["unchanged"] == 2 and again.json()["changed"] == 0


async def test_selection_clear_excludes_resources_the_caller_would_lose(api, database_engine):
    client, actors, _, rid = await fixture(api, database_engine, 3)
    owner = replace(actors[0], permissions=actors[0].permissions | {"resources:associate"})
    colleague = replace(
        owner,
        actor_id="colleague",
        display_name="Colleague",
        permissions=owner.permissions - {"resources:intake-manage"},
    )
    actors[0] = colleague
    url = await snapshot(client, {"ids": [rid, "map-1", "map-2"]})
    result = await client.put(url, headers=headers(), json={"target_set_id": None})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["changed"] == 0 and body["excluded"] == 3
    assert all("hidden from you" in row["reason"] for row in body["exclusions"])
    async with database_engine.connect() as conn:
        assert not set(
            await conn.scalars(select(resources.c.id).where(resources.c.set_id.is_(None)))
        )


async def test_bulk_lookups_accept_more_ids_than_driver_arguments(database_engine):
    """asyncpg allows 32,767 arguments; ID lists travel as one array parameter."""
    from app.sets.membership import busy_resources, complete_intake_assignments

    identifiers = [f"missing-{n}" for n in range(40000)]
    async with database_engine.begin() as conn:
        assert await busy_resources(conn, identifiers) == set()
        await complete_intake_assignments(conn, identifiers)
