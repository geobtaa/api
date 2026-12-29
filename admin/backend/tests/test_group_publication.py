from dataclasses import replace

import pytest
from sqlalchemy import func, insert, select, update
from test_managing_sets import create, headers
from test_resource_editor import patch, seed
from test_resources import BASE
from test_resources import api as resource_api

from app.activity import activity
from app.resources.models import projection_requests, resources
from app.sets.models import sets
from app.url_ids import encode_id

api = resource_api
pytestmark = pytest.mark.integration
SOURCE = "/api/v1/admin/sources/parent/publication"


async def fixture(api, engine, size=2):
    client, actors, scope, record = await seed(api)
    other = await create(client, set_id="second")
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions | {"resources:bulk-update", "resources:edit-published"},
    )
    async with engine.begin() as conn:
        await conn.execute(
            update(resources).values(
                gbl_mdVersion_s="Aardvark",
                dct_language_sm=["eng"],
                dct_accessRights_s="Public",
                schema_provider_s=None,
            )
        )
        row = dict((await conn.execute(select(resources))).mappings().one())
        await conn.execute(
            insert(resources),
            [{**row, "id": f"map-{i}", "set_id": other["set_id"]} for i in range(1, size)],
        )
    return client, actors, "/api/v1/admin/sets/" + scope["set_id"] + "/publication", record["id"]


async def command(client, url, target):
    summary = await client.get(url)
    assert summary.status_code == 200, summary.text
    return {"target": target, "revision": summary.json()["revision"]}


async def test_source_and_set_changes_are_atomic_scoped_and_replayable(api, database_engine):
    client, actors, url, rid = await fixture(api, database_engine, 3)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "map-2").values(publication_state="retired")
        )
    summary = (await client.get(SOURCE)).json()
    assert summary["counts"] == {"draft": 2} and summary["excluded"] == 1
    stale = await command(client, SOURCE, "published")
    change = await command(client, url, "published")
    # Retiring a Set after preview leaves the same Resources eligible.
    async with database_engine.begin() as conn:
        await conn.execute(update(sets).values(status="retired"))
    key = headers()
    for _ in range(2):
        result = await client.put(url, headers=key, json=change)
        assert result.status_code == 200, result.text
        assert result.json()["changed"] == 1
    assert (await client.put(SOURCE, headers=headers(), json=stale)).status_code == 409
    assert (await client.get(SOURCE)).json()["counts"] == {"published": 1, "draft": 1}
    change = await command(client, SOURCE, "published")
    result = await client.put(SOURCE, headers=headers(), json=change)
    assert result.json()["changed"] == 1
    change = await command(client, SOURCE, "unpublished")
    assert (await client.put(SOURCE, headers=headers(), json=change)).json()["changed"] == 2
    async with database_engine.connect() as conn:
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(projection_requests)
                .where(projection_requests.c.resource_version > 1)
            )
            == 4
        )
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(activity)
                .where(activity.c.action == "resource.updated")
            )
            == 4
        )
        assert await conn.scalar(select(resources.c.lock_version).where(resources.c.id == rid)) == 3
    staff = actors[0]
    actors[0] = replace(staff, set_ids=frozenset({"second"}))
    assert (await client.get(SOURCE)).status_code == 403
    assert (await client.get(url)).status_code == 404
    actors[0] = replace(staff, permissions=staff.permissions - {"resources:bulk-update"})
    assert (await client.put(SOURCE, headers=headers(), json=change)).status_code == 403


async def test_incomplete_blocks_entire_group_and_draft_removal_survives_edit(api, database_engine):
    client, _, url, rid = await fixture(api, database_engine)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id == "map-1").values(gbl_resourceClass_sm=[])
        )
    change = await command(client, SOURCE, "published")
    result = await client.put(SOURCE, headers=headers(), json=change)
    assert result.status_code == 422 and "map-1" in result.text and "Resource Class" in result.text
    assert (await client.get(SOURCE)).json()["counts"] == {"draft": 2}
    change = await command(client, url, "published")
    assert (await client.put(url, headers=headers(), json=change)).status_code == 200
    path = BASE + "/" + encode_id(rid) + "/publication"
    result = await client.put(path, headers=headers(), json={"lock_version": 2, "target": "draft"})
    assert result.json()["projection_status"] == "pending"
    assert result.json()["metadata"]["b1g_publication_state_s"] == "draft"
    edited = await patch(client, {"lock_version": 3, "values": {"dct_title_s": "New draft"}})
    assert edited.json()["projection_status"] == "pending"


async def test_publish_filtered_selection_across_pages_and_reject_stale_versions(
    api, database_engine
):
    client, _, _, rid = await fixture(api, database_engine, 32)

    async def snapshot(body):
        saved = await client.post(BASE + "/selections", headers=headers(), json=body)
        return BASE + "/selections/" + saved.json()["selection_id"] + "/publication"

    url = await snapshot({"q": "map-", "filters": {"publication": ["draft"]}})
    selected = await snapshot({"ids": ["map-1"]})
    old = await command(client, selected, "unpublished")
    change = await command(client, url, "published")
    key = headers()
    for _ in range(2):
        result = await client.put(url, headers=key, json=change)
        assert result.status_code == 200, result.text
        assert result.json()["changed"] == 31
    assert (await client.put(selected, headers=headers(), json=old)).status_code == 409
    selected = await snapshot({"ids": ["map-1"]})
    change = await command(client, selected, "draft")
    assert (await client.put(selected, headers=headers(), json=change)).json()["changed"] == 1
    assert (await client.get(SOURCE)).json()["counts"] == {"published": 30, "draft": 2}
    assert (await client.get(BASE + "/" + encode_id(rid))).json()["lock_version"] == 1


async def test_all_matches_standalone_publication_and_intake_scope(api, database_engine):
    client, actors, _, _ = await fixture(api, database_engine, 199)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).where(resources.c.id.like("map-%")).values(set_id=None)
        )
    saved = await client.post(BASE + "/selections", headers=headers(), json={"q": "map-"})
    assert saved.json()["total"] == 198
    url = BASE + "/selections/" + saved.json()["selection_id"] + "/publication"
    summary = (await client.get(url)).json()
    assert summary["counts"] == {"draft": 198}
    assert summary["exclusion_reasons"] == {}
    change = {"target": "published", "revision": summary["revision"]}
    owner = actors[0]
    actors[0] = replace(owner, permissions=owner.permissions - {"resources:edit-published"})
    assert (await client.put(url, headers=headers(), json=change)).status_code == 403
    actors[0] = replace(
        owner, actor_id="other", permissions=owner.permissions - {"resources:intake-manage"}
    )
    assert (await client.get(url)).status_code == 404
    assert (await client.get(BASE + "/map-1")).status_code == 404
    actors[0] = owner
    result = await client.put(url, headers=headers(), json=change)
    assert result.status_code == 200, result.text
    assert result.json()["changed"] == 198
    async with database_engine.connect() as conn:
        events = await conn.scalars(
            select(activity.c.resource_id).where(
                activity.c.action == "resource.updated", activity.c.set_id.is_(None)
            )
        )
        assert set(events) == {f"map-{i}" for i in range(1, 199)}
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(projection_requests)
                .where(projection_requests.c.resource_version == 2)
            )
            == 198
        )


async def test_mixed_selection_excludes_only_retired_resources(api, database_engine):
    client, _, _, rid = await fixture(api, database_engine, 8)
    await create(client, set_id="old")
    await create(client, set_id="removed")
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).where(resources.c.id == "map-1").values(set_id=None))
        await conn.execute(update(resources).where(resources.c.id == "map-2").values(set_id="old"))
        await conn.execute(update(sets).where(sets.c.set_id == "old").values(status="retired"))
        await conn.execute(
            update(resources).where(resources.c.id == "map-6").values(set_id="removed")
        )
        await conn.execute(
            update(sets).where(sets.c.set_id == "removed").values(deleted_at=func.now())
        )
        await conn.execute(
            update(resources).where(resources.c.id == "map-7").values(publication_state="retired")
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id.in_(["map-3", "map-4"]))
            .values(gbl_suppressed_b=True)
        )
    saved = await client.post(BASE + "/selections", headers=headers(), json={})
    path = BASE + "/selections/" + saved.json()["selection_id"]
    url = path + "/publication"
    summary = (await client.get(url)).json()
    assert summary["counts"] == {"draft": 7}
    assert summary["excluded"] == 1
    items = (await client.get(path)).json()["items"]
    reasons = {item["resource_id"]: item["publication_blocker"] for item in items}
    assert "retired" in reasons["map-7"]
    assert summary["exclusion_reasons"] == {reasons["map-7"]: 1}
    assert all(reason is None for key, reason in reasons.items() if key != "map-7")
    result = await client.put(
        url, headers=headers(), json={"target": "published", "revision": summary["revision"]}
    )
    assert result.json()["changed"] == 7
    async with database_engine.connect() as conn:
        published = dict(
            (
                await conn.execute(
                    select(resources.c.id, resources.c.gbl_suppressed_b).where(
                        resources.c.publication_state == "published"
                    )
                )
            ).all()
        )
        assert set(published) == {rid, *(f"map-{i}" for i in range(1, 7))}
        assert {key for key, suppressed in published.items() if suppressed} == {"map-3", "map-4"}
