import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from dataclasses import replace

import asyncpg
import pytest
from test_managing_sets import headers
from test_resource_csv import document, preview
from test_resource_editor import seed
from test_resources import BASE
from test_resources import api as resource_api

api = resource_api
pytestmark = pytest.mark.integration


async def test_facets_results_export_share_scope_and_filter_semantics(api, database_engine):
    client, actor, scope, _ = await seed(api)
    records = [
        ["a", "Map A", '["Maps", "Maps"]', '["Wisconsin"]', "P1", "[2000]"],
        ["b", "Map B", '["Maps"]', '["Minnesota"]', "P2", "[2001]"],
        ["c", "Dataset C", '["Datasets"]', '["Wisconsin"]', "P1", "[2000,2002]"],
    ]
    body, _ = await preview(
        client,
        scope,
        document(
            [
                "id",
                "dct_title_s",
                "gbl_resourceClass_sm",
                "dct_spatial_sm",
                "schema_provider_s",
                "gbl_indexYear_im",
            ],
            *records,
        ),
        "create",
    )
    assert (
        await client.post(BASE + "/csv/import", headers=headers(), json=body)
    ).status_code == 200
    contract = (await client.get(BASE + "/facets")).json()
    fields = {item["field"]: item["label"] for item in contract}
    assert fields["imports"] == "Import Batch"
    assert fields["date_accessioned"] == "Date Accessioned"
    assert fields["publication"] == "Publication Status"
    assert {
        "access",
        "creator",
        "format",
        "georeferenced",
        "keyword",
        "language",
        "local_collection",
        "place",
        "provider",
        "publisher",
        "resource_class",
        "resource_type",
        "subject",
        "theme",
        "time_period",
        "year",
        "publication",
        "set",
        "source",
    } <= fields.keys()
    assert not {"accrual_method", "harvest_workflow", "map_overlay"} & fields.keys()
    filters = json.dumps({"resource_class": ["Maps", "Datasets"], "place": ["Wisconsin"]})
    page = (await client.get(BASE, params={"filters": filters})).json()
    assert {item["id"] for item in page["items"]} == {"a", "c"}
    exported = await client.get(BASE + "/csv/export", params={"filters": filters})
    assert {row["ID"] for row in csv.DictReader(io.StringIO(exported.text))} == {"a", "c"}
    # Counts exclude the facet's own selections, retaining all other predicates.
    options = (
        await client.get(BASE + "/facets/resource_class", params={"filters": filters})
    ).json()
    assert {item["value"]: item["count"] for item in options["items"]} == {"Datasets": 1, "Maps": 1}
    all_classes = (await client.get(BASE + "/facets/resource_class")).json()
    assert next(item for item in all_classes["items"] if item["value"] == "Maps")["count"] == 2
    years = (await client.get(BASE, params={"filters": json.dumps({"year": ["2000"]})})).json()
    assert {item["id"] for item in years["items"]} == {"a", "c"}
    lc = (await client.get(BASE + "/facets/set")).json()["items"][0]
    assert lc["value"] == scope["set_id"] and lc["count"] == 4
    assert (await client.get(BASE, params={"filters": json.dumps({"set": [lc["value"]]})})).json()[
        "total"
    ] == 4
    search = await client.get(BASE + "/facets/provider", params={"term": "P", "limit": 1})
    assert search.json()["more"]
    second = await client.get(
        BASE + "/facets/provider", params={"term": "P", "limit": 1, "offset": 1}
    )
    assert second.json()["items"][0]["value"] != search.json()["items"][0]["value"]
    assert search.json()["total"] == 3
    for sort, expected in [
        ("count_desc", "P1"),
        ("count_asc", "P2"),
        ("alpha_asc", "P1"),
        ("alpha_desc", "Provider"),
    ]:
        sorted_page = (
            await client.get(
                BASE + "/facets/provider", params={"term": "P", "limit": 1, "sort": sort}
            )
        ).json()
        assert sorted_page["items"][0]["value"] == expected
        assert sorted_page["total"] == 3
    empty_page = (await client.get(BASE + "/facets/provider", params={"offset": 100})).json()
    assert empty_page["total"] == 3 and empty_page["items"] == []
    assert (await client.get(BASE + "/facets/provider", params={"term": "absent"})).json()[
        "total"
    ] == 0
    assert (
        await client.get(BASE + "/facets/provider", params={"sort": "invalid"})
    ).status_code == 422
    actor[0] = replace(actor[0], set_ids=frozenset())
    assert (await client.get(BASE + "/facets/provider")).json()["items"] == []
    assert (await client.get(BASE + "/facets/provider")).json()["total"] == 0
    assert (await client.get(BASE, params={"filters": filters})).json()["total"] == 0
    assert (
        list(
            csv.DictReader(
                io.StringIO(
                    (await client.get(BASE + "/csv/export", params={"filters": filters})).text
                )
            )
        )
        == []
    )


@pytest.mark.parametrize(
    "filters",
    [
        "null",
        "[]",
        "bad",
        '{"unknown":["x"]}',
        '{"year":["hello"]}',
        '{"year":["999999999999"]}',
        '{"provider":"x"}',
        '{"provider":[1]}',
        '{"set":["bad scope"]}',
    ],
)
async def test_invalid_facets_rejected_consistently(api, filters):
    client, _, _, _ = await seed(api)
    for path in ["", "/csv/export", "/facets/provider"]:
        assert (await client.get(BASE + path, params={"filters": filters})).status_code == 422
    assert (await client.get(BASE + "/facets/unknown")).status_code == 422


async def test_copy_producer_failure_and_early_disconnect(database_engine):
    from sqlalchemy import text

    from app.api.v1.resources import csv_connection
    from app.resources.copy_export import stream

    export_connection = asynccontextmanager(csv_connection)
    async with export_connection(database_engine) as connection:
        with pytest.raises(asyncpg.UndefinedColumnError):
            _ = [chunk async for chunk in stream(connection, text("SELECT missing_column"))]
    async with export_connection(database_engine) as connection:
        # Start a transaction as a selection access check would before disconnecting.
        assert await connection.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        generator = stream(connection, text("SELECT i FROM generate_series(1,1000000) i"))
        assert await anext(generator)
        await asyncio.wait_for(generator.aclose(), timeout=5)
        assert connection.invalidated
    async with database_engine.connect() as connection:
        assert await connection.scalar(text("SELECT 1")) == 1


async def test_include_exclude_nulls_all_and_scope(api):
    client, actors, scope, _ = await seed(api)
    body, _ = await preview(
        client,
        scope,
        document(
            ["id", "dct_title_s", "gbl_resourceClass_sm", "schema_provider_s", "gbl_indexYear_im"],
            ["both", "Both", '["Maps","Datasets"]', "P1", "[2000,2001]"],
            ["map", "Map", '["Maps"]', "P2", "[2000]"],
            ["missing", "Missing", "", "", ""],
        ),
        "create",
    )
    assert (
        await client.post(BASE + "/csv/import", headers=headers(), json=body)
    ).status_code == 200
    cases = [
        ({"provider": {"exclude": ["P1", "P2"]}}, {"missing", "editor/test"}),
        ({"resource_class": {"exclude": ["Maps"]}}, {"missing", "editor/test"}),
        ({"resource_class": {"include": ["Maps", "Datasets"], "operator": "and"}}, {"both"}),
        ({"resource_class": {"include": ["Maps"], "exclude": ["Datasets"]}}, {"map"}),
        ({"resource_class": ["Maps"], "provider": {"exclude": ["P1"]}}, {"map"}),
        ({"year": {"include": ["2000", "2001"], "operator": "and"}}, {"both"}),
        ({"year": {"exclude": ["2000"]}}, {"missing", "editor/test"}),
        ({"provider": {"include": ["P1", "P2"], "operator": "and"}}, set()),
        ({"set": {"exclude": [scope["set_id"]]}}, set()),
    ]
    for filters, expected in cases:
        params = {"filters": json.dumps(filters)}
        page = (await client.get(BASE, params=params)).json()
        assert {row["id"] for row in page["items"]} == expected, filters
        exported = await client.get(BASE + "/csv/export", params={**params, "format": "geomg"})
        assert {row["ID"] for row in csv.DictReader(io.StringIO(exported.text))} == expected
    filters = json.dumps({"resource_class": {"exclude": ["Maps"]}, "provider": ["P1"]})
    counts = (await client.get(BASE + "/facets/resource_class", params={"filters": filters})).json()
    assert {row["value"]: row["count"] for row in counts["items"]} == {"Maps": 1, "Datasets": 1}
    # Other facets' exclusions remain active in counts.
    counts = (await client.get(BASE + "/facets/provider", params={"filters": filters})).json()
    assert {row["value"] for row in counts["items"]} == {"Provider"}
    selected = await client.get(
        BASE + "/csv/export",
        params={"ids": ["both", "map"], "filters": json.dumps({"provider": {"exclude": ["P1"]}})},
    )
    assert {row["ID"] for row in csv.DictReader(io.StringIO(selected.text))} == {"map"}
    actors[0] = replace(actors[0], set_ids=frozenset())
    for path in ["", "/facets/provider"]:
        assert (await client.get(BASE + path, params={"filters": filters})).json()["items"] == []
    exported = await client.get(BASE + "/csv/export", params={"filters": filters})
    assert list(csv.DictReader(io.StringIO(exported.text))) == []


@pytest.mark.parametrize(
    "selection",
    [
        {"include": "Maps"},
        {"exclude": [1]},
        {"exclude": ["Maps"], "include": ["Maps"]},
        {"operator": "xor"},
        {"unexpected": []},
        {"exclude": ["invalid"], "operator": []},
    ],
)
async def test_invalid_include_exclude(api, selection):
    client, _, _, _ = await seed(api)
    for path in ["", "/csv/export", "/facets/provider"]:
        response = await client.get(
            BASE + path, params={"filters": json.dumps({"provider": selection})}
        )
        assert response.status_code == 422


async def test_operational_facets_dates_imports_and_exports(api, database_engine):
    from datetime import date, datetime

    from sqlalchemy import update

    from app.resources.models import resources

    client, actor, scope, _ = await seed(api)
    body, _ = await preview(
        client,
        scope,
        document(["id", "dct_title_s"], ["older", "Older"], ["newer", "Newer"]),
        "create",
    )
    assert (
        await client.post(BASE + "/csv/import", headers=headers(), json=body)
    ).status_code == 200
    async with database_engine.begin() as connection:
        await connection.execute(
            update(resources)
            .where(resources.c.id == "older")
            .values(
                import_id="legacy-batch",
                b1g_isHarvested_b=False,
                b1g_dateAccessioned_s=date(2026, 9, 1),
                date_created_dtsi=datetime(2026, 9, 1),
            )
        )
        await connection.execute(
            update(resources)
            .where(resources.c.id == "newer")
            .values(
                b1g_isHarvested_b=True,
                b1g_lastHarvested_dt=datetime(2026, 9, 23, 23, 59),
                b1g_harvestWorkflow_s="py_ogm_aardvark",
                b1g_dct_accrualMethod_s="Harvest",
                b1g_dct_accrualPeriodicity_s="Monthly",
                b1g_websitePlatform_s="ArcGIS",
                b1g_dcat_endpointDescription_s="API",
                date_created_dtsi=datetime(2026, 9, 23, 23, 59),
            )
        )
    for field, value in {
        "is_harvested": "true",
        "harvest_workflow": "py_ogm_aardvark",
        "accrual_method": "Harvest",
        "accrual_periodicity": "Monthly",
        "website_platform": "ArcGIS",
        "endpoint_description": "API",
    }.items():
        response = await client.get(BASE + "/facets/" + field)
        assert response.status_code == 200, response.text
        assert any(item["value"] == value for item in response.json()["items"])
        result = await client.get(BASE, params={"filters": json.dumps({field: [value]})})
        assert [item["id"] for item in result.json()["items"]] == ["newer"]
    filters = json.dumps({"date_created": {"from": "2026-09-23", "to": "2026-09-23"}})
    result = await client.get(BASE, params={"filters": filters})
    assert [item["id"] for item in result.json()["items"]] == ["newer"]
    exported = await client.get(BASE + "/csv/export", params={"filters": filters})
    assert [row["ID"] for row in csv.DictReader(io.StringIO(exported.text))] == ["newer"]
    dates = await client.get(BASE + "/facets/date_accessioned")
    assert any(item["value"] == "2026-09-01" for item in dates.json()["items"])
    batches = await client.get(BASE + "/facets/imports", params={"sort": "recent"})
    assert batches.status_code == 200, batches.text
    assert any(item["value"] == "legacy-batch" for item in batches.json()["items"])
    assert any(item["timestamp"] for item in batches.json()["items"])
    timestamps = [item["timestamp"] for item in batches.json()["items"] if item["timestamp"]]
    assert timestamps == sorted(timestamps, reverse=True)
    for item in batches.json()["items"]:
        result = await client.get(
            BASE, params={"filters": json.dumps({"imports": [item["value"]]})}
        )
        assert result.json()["total"] == item["count"]
        by_id = await client.get(BASE, params={"q": item["value"]})
        assert by_id.json()["total"] == item["count"]
    for invalid in [
        {"date_created": {"from": "2026-09-24", "to": "2026-09-23"}},
        {"date_created": {"to": "nonsense"}},
        {"provider": {"from": "2026-09-23"}},
        {"is_harvested": ["maybe"]},
    ]:
        assert (await client.get(BASE, params={"filters": json.dumps(invalid)})).status_code == 422
    actor[0] = replace(actor[0], set_ids=frozenset())
    assert (await client.get(BASE + "/facets/imports")).json()["items"] == []


async def test_advanced_search_groups_phrases_suggestions_and_scope(api, database_engine):
    from datetime import date, datetime

    from sqlalchemy import update

    from app.resources.models import resources

    client, actors, scope, _ = await seed(api)
    body, _ = await preview(
        client,
        scope,
        document(
            ["id", "dct_title_s"],
            ["county", "Road map"],
            ["other", "Road atlas"],
            ["excluded", "Road survey"],
            ["wrong", "Lake survey"],
        ),
        "create",
    )
    assert (
        await client.post(BASE + "/csv/import", headers=headers(), json=body)
    ).status_code == 200
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources)
            .where(resources.c.id != "editor/test")
            .values(
                dct_creator_sm=["Park, Sam"],
                dct_publisher_sm=["Society"],
                dct_description_sm=["Field notes", "Census"],
                dcat_keyword_sm=["resurvey"],
                b1g_localCollectionLabel_sm=["State series"],
                dct_language_sm=["eng"],
                b1g_language_sm=["English"],
                gbl_georeferenced_b=True,
                gbl_indexYear_im=[1940, 2025],
                b1g_dateAccessioned_s=date(2026, 8, 31),
            )
        )
        await conn.execute(
            update(resources)
            .where(resources.c.id == "county")
            .values(
                dct_spatial_sm=["York"],
                gbl_dateRange_drsim=["[1980 TO 1985]"],
                b1g_dateAccessioned_dt=datetime(2026, 9, 1, 23, 59),
            )
        )
        await conn.execute(
            update(resources).where(resources.c.id != "county").values(dct_spatial_sm=["New York"])
        )
        await conn.execute(
            update(resources).where(resources.c.id == "excluded").values(dct_subject_sm=["Water"])
        )

    async def results(rows, q=""):
        response = await client.get(BASE, params={"q": q, "filters": json.dumps({"adv_q": rows})})
        assert response.status_code == 200, response.text
        return {r["id"] for r in response.json()["items"]}

    rows = [
        {"op": "AND", "f": "title", "q": "road"},
        {"op": "AND", "f": "place", "q": "York", "exact": True},
        {"op": "NOT", "f": "subject", "q": "water"},
        {"op": "OR", "f": "title", "q": "survey"},
    ]
    assert await results(rows[:2]) == {"county"}
    assert await results(rows) == {"county"}
    assert await results(rows[:2] + rows[3:]) == {"county", "excluded"}
    assert await results([rows[2]], "resurvey PARK society") == {"county", "other", "wrong"}
    assert await results([], "editor/test") == {"editor/test"}
    assert await results([], "2026-09-01") == {"county"}
    assert await results([], "1984") == {"county"}
    assert await results([{"op": "AND", "f": "year_range", "from": "1981", "to": "1982"}]) == {
        "county"
    }
    assert await results([{"op": "AND", "f": "year_range", "to": "1900"}]) == {"editor/test"}
    assert await results([], '"notes census"') == set()
    assert await results([{"op": "AND", "f": "id", "q": "%_"}]) == set()
    assert await results([{"op": "AND", "f": "all_fields", "q": '"field notes" series'}]) == {
        "county",
        "excluded",
        "other",
        "wrong",
    }
    for field, value in {
        "creator": "Park, Sam",
        "publisher": "Society",
        "local_collection": "State series",
        "time_period": "1900-1949",
        "georeferenced": "true",
        "language": "English",
    }.items():
        options = await client.get(
            BASE + "/facets/" + field, params={"filters": json.dumps({"adv_q": rows})}
        )
        assert options.status_code == 200, options.text
        assert [(r["value"], r["count"]) for r in options.json()["items"]] == [(value, 1)]
        assert await results([*rows, {"op": "AND", "f": field, "q": value, "exact": True}]) == {
            "county"
        }
    assert await results(
        [{"op": "AND", "f": "date_accessioned", "from": "2026-09-01", "to": "2026-09-01"}]
    ) == {"county"}
    assert await results([{"op": "AND", "f": "date_accessioned", "to": "2026-08-31"}]) == {
        "excluded",
        "other",
        "wrong",
    }
    actors[0] = replace(actors[0], set_ids=frozenset())
    assert await results(rows) == set()


async def test_map_overlay_uses_latest_local_annotation_when_available(api, database_engine):
    from sqlalchemy import text

    client, _, _, _ = await seed(api)
    params = {"filters": json.dumps({"adv_q": [{"op": "AND", "f": "map_overlay", "q": "true"}]})}
    for path in ("", "/facets/map_overlay", "/csv/export"):
        assert (await client.get(BASE + path, params=params)).status_code == 422
    async with database_engine.begin() as conn:
        await conn.execute(
            text("CREATE TABLE resource_allmaps(id int, resource_id text, annotated boolean)")
        )
        await conn.execute(
            text(
                "INSERT INTO resource_allmaps VALUES (2,'editor/test',true),(1,'editor/test',false)"
            )
        )
    assert "map_overlay" in {item["field"] for item in (await client.get(BASE + "/facets")).json()}
    assert (await client.get(BASE, params=params)).json()["total"] == 1
    assert (await client.get(BASE + "/facets/map_overlay")).json()["items"][0]["value"] == "true"


async def test_invalid_search_rows_are_rejected_before_browse_export_and_selection(api):
    client, _, _, _ = await seed(api)
    for row in [
        {"op": "AND", "f": "year_range", "from": "2000", "to": "1999"},
        {"op": "XOR", "f": "id", "q": "abc"},
        {"op": "AND", "f": "invalid", "q": "test"},
        {"op": "NOT", "f": "year", "q": "abc"},
        {"op": "AND", "f": "title", "q": ""},
        {"op": "AND", "f": "date_accessioned", "from": "2026-02-30"},
        {"op": "OR", "f": "place", "q": [1]},
        {"op": "AND", "f": "adv_q", "q": "abc"},
    ]:
        filters = {"adv_q": [row]}
        for path in ("", "/facets/place", "/csv/export"):
            r = await client.get(BASE + path, params={"filters": json.dumps(filters)})
            assert r.status_code == 422
        r = await client.post(BASE + "/selections", json={"filters": filters}, headers=headers())
        assert r.status_code == 422


async def test_find_import_evidence_and_code_by_keyword_partial_or_exact_value(
    api, database_engine
):
    from sqlalchemy import select, update

    from app.resources.models import evidence, resources

    client, _, scope, _ = await seed(api)
    async with database_engine.begin() as conn:
        batch = str(await conn.scalar(select(evidence.c.import_id)))
        await conn.execute(update(resources).values(import_id=None, b1g_code_s="MN_50%"))
    for q in (batch, "mn_50%"):
        result = await client.get(BASE, params={"q": q})
        assert [row["id"] for row in result.json()["items"]] == ["editor/test"]
    for field, term, full in (("imports", batch[:8], batch), ("code", "mn_", "MN_50%")):
        options = await client.get(BASE + "/facets/" + field, params={"term": term})
        assert [(r["value"], r["count"]) for r in options.json()["items"]] == [(full, 1)]
        for value, exact, count in [(term, False, 1), (term, True, 0), (full, True, 1)]:
            filters = {"adv_q": [{"op": "AND", "f": field, "q": value, "exact": exact}]}
            params = {"set_id": scope["set_id"], "filters": json.dumps(filters)}
            assert (await client.get(BASE, params=params)).json()["total"] == count
            csv_data = await client.get(BASE + "/csv/export", params=params)
            assert len(list(csv.DictReader(io.StringIO(csv_data.text)))) == count


async def test_status_text_is_exact_and_date_created_uses_the_displayed_fallback(
    api, database_engine
):
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.resources.models import resources

    client, _, _, _ = await seed(api)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(
                publication_state="unpublished",
                date_created_dtsi=None,
                created_at=datetime(2026, 8, 31, 23, 59, tzinfo=UTC),
            )
        )
    for term, count in [("Published", 0), ("Unpublished", 1)]:
        filters = {
            "adv_q": [
                {"op": "AND", "f": "date_created", "from": "2026-08-31", "to": "2026-08-31"},
                {"op": "AND", "f": "publication", "q": term},
            ]
        }
        result = await client.get(BASE, params={"filters": json.dumps(filters)})
        assert result.json()["total"] == count
