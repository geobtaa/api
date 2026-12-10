"""Opt-in tests against local PostGIS/Elasticsearch, using disposable schema/index names."""

import copy
import json
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from databases import Database
from elasticsearch import AsyncElasticsearch
from shapely.geometry import box

from app.elasticsearch import search
from app.elasticsearch.mappings import INDEX_MAPPING
from app.gazetteer.importers import overture_importer
from app.services.extent import service
from app.services.extent.classifier import STATE_CODES, VERSION
from db.config import DATABASE_URL
from db.migrations.overture_extent import STATEMENTS

pytestmark = pytest.mark.skipif(
    os.getenv("EXTENT_INTEGRATION") != "1", reason="Set EXTENT_INTEGRATION=1 for local services"
)


@pytest.mark.asyncio
async def test_import_persistence_and_search_end_to_end(monkeypatch):
    url = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    assert urlparse(url).hostname in {"localhost", "127.0.0.1", "::1"}
    schema = "test_extent_" + uuid4().hex
    index = "test-extent-" + uuid4().hex
    admin = Database(url)
    db = Database(url, server_settings={"search_path": schema + ",public"})
    es = AsyncElasticsearch("http://localhost:9200")
    await admin.connect()
    await admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        await db.connect()
        await db.execute("CREATE TABLE resources(id TEXT PRIMARY KEY,dcat_bbox TEXT)")
        for statement in STATEMENTS[1:]:
            await db.execute(statement)
        monkeypatch.setattr(service, "database", db)
        monkeypatch.setattr(overture_importer, "database", db)
        monkeypatch.setattr(service, "_classifiers", {})
        release = "2099-01-01.0"

        def record(id, name, subtype, country="US", region=None, parent=None):
            return dict(
                id=id,
                name=name,
                subtype=subtype,
                country=country,
                region=region,
                parent_division_id=parent,
                hierarchies="[]",
                version=1,
                sources="[]",
            )

        records = [record("us", "United States", "country")]
        geometries = {"us": box(-130, 20, -60, 55)}
        for code in sorted(STATE_CODES):
            records.append(record(code, code, "region", region="US-" + code, parent="us"))
            geometries[code] = box(-125, 22, -124, 23)
        geometries["PA"] = box(-80.5, 39.7, -74.7, 42.3)
        geometries["OH"] = box(-84.8, 38.4, -80.5, 42)
        records.append(record("county", "Example County", "county", region="US-PA", parent="PA"))
        geometries["county"] = box(-80.4, 40, -79.6, 40.8)
        areas = [(id + "-area", id, 1, "[]", geometry.wkb) for id, geometry in geometries.items()]
        with pytest.raises(ValueError, match="land boundaries"):
            await overture_importer.import_records(release, records, areas[:-1], {})
        assert await db.fetch_val("SELECT count(*) FROM overture_releases") == 0
        result = await overture_importer.import_records(release, records, areas, {})
        assert result["status"] == "ready"
        assert (await overture_importer.import_records(release, records, areas, {}))[
            "status"
        ] == "already_ready"
        mapping = copy.deepcopy(INDEX_MAPPING)
        await es.indices.create(index=index, body=mapping)
        await service.prepare_index(es, index, release)
        samples = {
            "pa-map": "-80.5,39.7,-74.7,42.3",
            "oh-map": "-84.8,38.4,-80.5,42",
            "county-map": "-80.4,40,-79.6,40.8",
            "coal-region-map": "-80.4,40,-78,41.5",
            "national-map": "-130,20,-60,55",
        }
        for id, bounds in samples.items():
            await db.execute("INSERT INTO resources VALUES (:id,:bbox)", {"id": id, "bbox": bounds})
            with service.extent_release(release):
                fields = await service.index_fields({"id": id, "dcat_bbox": bounds})
            doc = {
                "id": id,
                "dct_title_s": id,
                "publication_state": "published",
                "gbl_resourceClass_sm": ["Maps"],
                "h3_res5": ["test-cell"],
                **fields,
            }
            await es.index(index=index, id=id, document=doc)
        await es.indices.refresh(index=index)
        await service.validate_index(es, index)
        monkeypatch.setattr(search, "es", es)
        monkeypatch.setattr(search, "relevance_version", lambda: "legacy")
        monkeypatch.setenv("ELASTICSEARCH_INDEX", index)
        # Avoid external response caches; all assertions exercise Elasticsearch itself.
        monkeypatch.setattr(search, "_get_cached_search_aggregations", _none)
        monkeypatch.setattr(search, "_store_cached_search_aggregations", _none)
        monkeypatch.setattr(search, "_get_cached_facet_values", _none)
        monkeypatch.setattr(search, "_store_cached_facet_values", _none)
        p = search.SearchParams(
            index_name=index,
            include_filter_operator="and",
            include_filters={
                "geo_extent": ["statewide"],
                "geo_extent_state": ["PA"],
                "gbl_resourceClass_sm": ["Maps"],
            },
        )
        selection = await search.FacetService().prepare(p, p.criteria())
        plan = search.SearchQueryBuilder(p, p.criteria(), selection).build()
        response = (await es.search(index=index, body=plan.search_query)).body
        assert [h["_id"] for h in response["hits"]["hits"]] == ["pa-map"]
        counts = response["aggregations"]["geo_extent"]["scope"]["values"]["buckets"]
        assert {b["key"] for b in counts} >= {"statewide", "county_wide", "regional"}
        p.include_filters["geo_extent"].append("county_wide")
        plan = search.SearchQueryBuilder(p, p.criteria(), selection).build()
        response = (await es.search(index=index, body=plan.search_query)).body
        assert {h["_id"] for h in response["hits"]["hits"]} == {"pa-map", "county-map"}
        values = await search.get_facet_values(
            "geo_extent", include_filters=p.include_filters, include_filter_operator="and"
        )
        assert {b["key"] for b in values} >= {"statewide", "county_wide", "regional"}
        p.exclude_filters = {"geo_extent": ["county_wide"]}
        plan = search.SearchQueryBuilder(p, p.criteria(), selection).build()
        response = (await es.search(index=index, body=plan.search_query)).body
        assert {h["_id"] for h in response["hits"]["hits"]} == {"pa-map"}
        map_result = await search.map_h3_aggregation(
            include_filters=p.include_filters,
            exclude_filters=p.exclude_filters,
            include_filter_operator="and",
            resolution=5,
        )
        assert map_result["hexes"] == [["test-cell", 1]]
        # The disabled case hides facets and fails closed for explicit selections.
        meta = (await es.indices.get_mapping(index=index))[index]["mappings"]["_meta"]
        meta["extent_ready"] = False
        await es.indices.put_mapping(index=index, body={"_meta": meta})
        plain = search.SearchParams(index_name=index)
        hidden = await search.FacetService().prepare(plain, plain.criteria())
        assert "geo_extent" not in hidden.aggregations
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as error:
            await search.get_facet_values("geo_extent")
        assert error.value.status_code == 503
        # Removed source geometry invalidates the persisted classification, including state IDs.
        unknown = await service.enrich_resource({"id": "pa-map", "dcat_bbox": None}, release)
        assert unknown["category"] == "unknown" and unknown["states"] == []
        stored = await db.fetch_val("SELECT result FROM resource_extent WHERE resource_id='pa-map'")
        assert json.loads(stored)["classifier_version"] == VERSION
        # Preparing another release preserves both the old reference and its classifications.
        next_release = "2099-02-01.0"
        await overture_importer.import_records(next_release, records, areas, {})
        refreshed = await service.enrich_resource(
            {"id": "pa-map", "dcat_bbox": samples["pa-map"]}, next_release
        )
        assert refreshed["category"] == "statewide"
        versions = await db.fetch_all(
            "SELECT release,result->>'category' AS category FROM resource_extent "
            "WHERE resource_id='pa-map' ORDER BY release"
        )
        assert [(v["release"], v["category"]) for v in versions] == [
            (release, "unknown"),
            (next_release, "statewide"),
        ]
        with pytest.raises(RuntimeError, match="fresh atomic"):
            await service.prepare_index(es, index, next_release)
    finally:
        await es.options(ignore_status=[404]).indices.delete(index=index)
        await es.close()
        await db.disconnect()
        await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await admin.disconnect()


async def _none(*args, **kwargs):
    return None
