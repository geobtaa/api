import asyncio
import csv
import io
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import DBAPIError
from test_jobs import MANAGER, setup
from test_managing_sets import api as set_api
from test_managing_sets import headers

from app.resources.csv_schema import validate_export
from app.resources.distribution_csv import COLUMNS, TYPE_IDS
from app.resources.models import distributions, resources
from app.resources.selection_models import selection_items, selections

api = set_api
pytestmark = pytest.mark.integration
BASE = "/api/v1/admin/resources/selections"
EXPORT = "/api/v1/admin/resources/csv/export"
DISTRIBUTIONS = "/api/v1/admin/resources/csv/distributions/export"


async def test_distribution_export_matches_search_and_selection_scope(api, database_engine):
    client, actor = api
    body, _ = await setup(api, database_engine, 3)
    async with database_engine.begin() as connection:
        await connection.execute(
            update(resources).where(resources.c.id != "resource-2").values(schema_provider_s="Maps")
        )
        await connection.execute(
            insert(distributions),
            [
                dict(
                    resource_id=f"resource-{n}",
                    distribution_type_id=TYPE_IDS["download"],
                    url=f"https://example.org/{n}/{position}",
                    label=f"=Link {position}",
                    position=position,
                )
                for n, position in [(0, 0), (1, 1), (1, 0)]
            ],
        )

    async def rows(**params):
        response = await client.get(DISTRIBUTIONS, params=params)
        assert response.status_code == 200, response.text
        assert 'filename="distributions.csv"' in response.headers["content-disposition"]
        reader = csv.DictReader(io.StringIO(response.text))
        assert reader.fieldnames == [*COLUMNS, "_csv_encoding"]
        return list(reader)

    filters = '{"provider":["Maps"]}'
    matches = await rows(q="Resource 1", filters=filters, set_id=body["set_id"])
    assert [(r["friendlier_id"], r["reference_type"], r["label"]) for r in matches] == [
        ("resource-1", "download", "'=Link 0"),
        ("resource-1", "download", "'=Link 1"),
    ]
    assert await rows(filters='{"provider":["Other"]}') == []
    assert await rows(set_id="another-set") == []
    assert await rows(ids=["resource-1", "resource-2"]) == matches
    saved = await client.post(BASE, headers=headers(), json={"ids": ["resource-1"]})
    selection = {"selection_id": saved.json()["selection_id"]}
    assert await rows(**selection) == matches
    assert (await client.get(DISTRIBUTIONS, params=selection | {"q": "other"})).status_code == 422
    actor[0] = replace(MANAGER, set_ids=frozenset())
    assert await rows(ids=["resource-1"]) == []
    assert (await client.get(DISTRIBUTIONS, params=selection)).status_code == 404


async def test_csv_exports_all_saved_members_with_current_values(api, database_engine):
    client, _ = api
    await setup(api, database_engine, 113)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id != "resource-112")
            .values(schema_provider_s="Maps")
        )
    saved = await client.post(BASE, headers=headers(), json={"filters": {"provider": ["Maps"]}})
    assert saved.json()["total"] == 112
    # Re-running the filter after this swap would give the right count but wrong IDs.
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-0")
            .values(schema_provider_s="Changed", lock_version=2)
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "resource-112")
            .values(schema_provider_s="Maps")
        )
    params = {"selection_id": saved.json()["selection_id"]}
    response = await client.get(EXPORT, params=params)
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 112
    assert {row["ID"] for row in rows} == {f"resource-{n}" for n in range(112)}
    assert rows[0]["Institutional Holdings"] == "Changed"

    empty = await client.post(BASE, headers=headers(), json={"q": "no matches"})
    response = await client.get(EXPORT, params={"selection_id": empty.json()["selection_id"]})
    assert response.status_code == 200
    reader = csv.DictReader(io.StringIO(response.text))
    assert "ID" in reader.fieldnames
    assert list(reader) == []


async def test_csv_selection_rechecks_access_and_rejects_mixed_scopes(api, database_engine):
    client, actor = api
    body, _ = await setup(api, database_engine)
    saved = await client.post(BASE, headers=headers(), json={"ids": ["resource-1"]})
    params = {"selection_id": saved.json()["selection_id"]}
    response = await client.get(EXPORT, params=params)
    assert validate_export(io.StringIO(response.text)) == 1
    assert [r["ID"] for r in csv.DictReader(io.StringIO(response.text))] == ["resource-1"]
    for extra in [
        {"q": "other"},
        {"ids": "resource-0"},
        {"set_id": body["set_id"]},
        {"filters": '{"publication":["draft"]}'},
    ]:
        assert (await client.get(EXPORT, params=params | extra)).status_code == 422
    assert (await client.get(EXPORT, params={"selection_id": str(uuid4())})).status_code == 404
    actor[0] = replace(MANAGER, actor_id="another-user")
    assert (await client.get(EXPORT, params=params)).status_code == 404
    actor[0] = replace(MANAGER, set_ids=frozenset())
    assert (await client.get(EXPORT, params=params)).status_code == 404


async def test_all_matching_selection_is_set_based_paginated_immutable_and_replayable(
    api, database_engine
):
    client, actor = api
    await setup(api, database_engine, 1005)
    key = uuid4()
    first, replay = await asyncio.gather(
        *[client.post(BASE, headers=headers(key), json={}) for _ in range(2)]
    )
    assert first.status_code == replay.status_code == 201, first.text
    assert first.json() == replay.json()
    assert first.json()["total"] == 1005
    sid = first.json()["selection_id"]
    page = await client.get(BASE + "/" + sid + "?offset=1000&limit=500")
    assert page.status_code == 200, page.text
    assert len(page.json()["items"]) == 5
    assert page.json()["total"] == 1005
    async with database_engine.begin() as connection:
        await connection.execute(
            update(resources).where(resources.c.id == "resource-0").values(lock_version=2)
        )
    saved = (await client.get(BASE + "/" + sid + "?limit=1")).json()["items"][0]
    assert saved["resource_version"] == 1 and saved["current_version"] == 2
    for statement in [
        update(selection_items).values(resource_version=3),
        update(selections).values(query={"q": "changed"}),
        insert(selection_items).values(
            selection_id=UUID(sid),
            resource_id="other",
            set_id=saved["set_id"],
            resource_version=1,
        ),
    ]:
        with pytest.raises(DBAPIError):
            async with database_engine.begin() as connection:
                await connection.execute(statement)
    assert (
        await client.post(BASE, headers=headers(key), json={"q": "different"})
    ).status_code == 409
    actor[0] = replace(MANAGER, set_ids=frozenset())
    assert (await client.get(BASE + "/" + sid)).status_code == 404
    assert (await client.post(BASE, headers=headers(key), json={})).status_code == 404
    actor[0] = replace(MANAGER, actor_id="another-user")
    assert (await client.get(BASE + "/" + sid)).status_code == 404
    actor[0] = replace(MANAGER, kind="service_account")
    assert (await client.post(BASE, headers=headers(), json={})).status_code == 403


async def test_selection_predicates_match_search_and_invalid_ids_fail_atomically(
    api, database_engine
):
    client, _ = api
    body, _ = await setup(api, database_engine, 20)
    query = {
        "q": "Resource 1",
        "set_id": body["set_id"],
        "filters": {"publication": ["draft"]},
    }
    snapshot = await client.post(BASE, headers=headers(), json=query)
    assert snapshot.status_code == 201, snapshot.text
    assert snapshot.json()["total"] == 11
    assert (
        await client.post(BASE, headers=headers(), json={"ids": ["missing"]})
    ).status_code == 404
    assert (
        await client.post(BASE, headers=headers(), json={"filters": {"unknown": []}})
    ).status_code == 422
    assert (await client.post(BASE, headers=headers(), json={"ids": []})).status_code == 422
    selected = await client.post(BASE, headers=headers(), json={"ids": ["resource-0"]})
    assert selected.status_code == 201 and selected.json()["total"] == 1
    async with database_engine.connect() as connection:
        assert len((await connection.execute(select(selections))).all()) == 2


async def test_selection_query_configuration_is_bounded():
    from pydantic import ValidationError

    from app.resources.selections import SelectionRequest

    with pytest.raises(ValidationError, match="at most 1 MB"):
        SelectionRequest(filters={"provider": ["x" * 1_000_001]})
