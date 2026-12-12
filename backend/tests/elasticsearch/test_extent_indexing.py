"""Every indexing path shares the same classifier and retains the source footprint."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from shapely.geometry import box

from app.elasticsearch import index
from app.services.bridge_sync import search_index as bridge
from app.services.extent import service
from app.services.extent.classifier import VERSION, Classifier, Reference
from scripts import reindex_atomic as atomic


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["ordinary", "atomic", "bridge"])
async def test_bbox_refresh_and_removal_across_indexers(monkeypatch, path):
    release = "2026-10-21.0"
    ref = Reference("pa", "Pennsylvania", "region", "US", "US-PA", "pa", box(0, 0, 10, 1))
    classifier = Classifier([ref], release)
    monkeypatch.setattr(service, "load_classifier", AsyncMock(return_value=classifier))
    database = MagicMock(fetch_one=AsyncMock(return_value=None), execute=AsyncMock())
    monkeypatch.setattr(service, "database", database)
    es = MagicMock()
    es.indices.get_mapping = AsyncMock(
        return_value={
            "concrete": {
                "mappings": {
                    "_meta": {
                        "extent_release": release,
                        "extent_classifier_version": VERSION,
                    }
                }
            }
        }
    )
    es.index = AsyncMock()
    monkeypatch.setattr(index, "es", es)
    monkeypatch.setattr(index, "get_resource_summaries", AsyncMock(return_value=[]))
    monkeypatch.setattr(index, "get_spatial_facets", AsyncMock(return_value=None))
    monkeypatch.setattr(index, "get_allmaps_overlay_status", AsyncMock(return_value=False))
    monkeypatch.setattr(bridge, "es", es)
    monkeypatch.setattr(atomic, "_prefetch_summaries_by_id", AsyncMock(return_value={}))
    monkeypatch.setattr(atomic, "_prefetch_spatial_facets_by_id", AsyncMock(return_value={}))
    monkeypatch.setattr(
        atomic, "_prefetch_allmaps_overlay_status_by_id", AsyncMock(return_value={})
    )

    for raw, category in [("0,0,10,1", "statewide"), ("0,0,1,1", "regional"), (None, "unknown")]:
        row = {"id": "map", "dct_title_s": "Map", "dcat_bbox": raw}
        if path == "ordinary":
            document = (await index.prepare_bulk_data([row], "concrete"))[0]
        elif path == "atomic":
            monkeypatch.setattr(atomic, "_db_rows_for_ids", AsyncMock(return_value={"map": row}))
            with service.extent_release(release):
                document = (await atomic._prepare_documents_for_chunk(["map"]))[0][1]
        else:
            monkeypatch.setattr(
                bridge, "database", MagicMock(fetch_all=AsyncMock(return_value=[row]))
            )
            result = await bridge._index_changed_resource_batch(["map"], index_name="concrete")
            assert result["errors"] == 0
            document = es.index.call_args.kwargs["document"]
        assert document["geo_extent"] == category
        assert document["geo_extent_state"] == ([] if raw is None else ["pa"])
        assert document["extent_release"] == release
        assert document["dcat_bbox_original"] == raw
    assert database.execute.await_count == 3
