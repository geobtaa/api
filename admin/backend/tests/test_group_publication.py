from dataclasses import replace

import pytest
from sqlalchemy import func, insert, select, update
from test_managing_sets import create, headers
from test_resource_editor import patch, seed
from test_resources import BASE
from test_resources import api as resource_api

from app.activity import activity
from app.resources.models import projection_requests, resources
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
                dct_license_sm=["https://example.org/license"],
                b1g_language_sm=["English"],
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
            update(resources).where(resources.c.id == "map-2").values(gbl_suppressed_b=True)
        )
    summary = (await client.get(SOURCE)).json()
    assert summary["counts"] == {"draft": 2} and summary["excluded"] == 1
    stale = await command(client, SOURCE, "published")
    change = await command(client, url, "published")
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
            update(resources).where(resources.c.id == "map-1").values(dct_license_sm=[])
        )
    change = await command(client, SOURCE, "published")
    result = await client.put(SOURCE, headers=headers(), json=change)
    assert result.status_code == 422 and "map-1" in result.text and "Licenses" in result.text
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
