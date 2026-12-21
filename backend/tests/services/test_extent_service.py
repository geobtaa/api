import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.extent import service
from app.services.extent.classifier import VERSION, fingerprint


@pytest.mark.asyncio
async def test_removed_bbox_recomputes_and_persists(monkeypatch):
    db = MagicMock(
        fetch_one=AsyncMock(return_value={"fingerprint": "old", "result": "{}"}),
        execute=AsyncMock(),
    )
    monkeypatch.setattr(service, "database", db)
    result = {"category": "unknown", "states": [], "fingerprint": fingerprint(None, "r1")}
    classifier = MagicMock(classify=MagicMock(return_value=result))
    monkeypatch.setattr(service, "load_classifier", AsyncMock(return_value=classifier))
    assert await service.enrich_resource({"id": "map", "dcat_bbox": None}, "r1") == result
    classifier.classify.assert_called_once_with(None)
    assert json.loads(db.execute.call_args.args[1]["result"])["category"] == "unknown"


@pytest.mark.asyncio
async def test_cached_and_dry_run(monkeypatch):
    raw = "0,0,1,1"
    result = {"category": "local"}
    db = MagicMock(
        fetch_one=AsyncMock(
            return_value={"fingerprint": fingerprint(raw, "r1"), "result": json.dumps(result)}
        ),
        execute=AsyncMock(),
    )
    monkeypatch.setattr(service, "database", db)
    load = AsyncMock()
    monkeypatch.setattr(service, "load_classifier", load)
    assert (
        await service.enrich_resource({"id": "map", "dcat_bbox": raw}, "r1", persist=False)
        == result
    )
    load.assert_not_called()
    db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_transient_failure_is_not_persisted(monkeypatch):
    db = MagicMock(fetch_one=AsyncMock(return_value=None), execute=AsyncMock())
    monkeypatch.setattr(service, "database", db)
    monkeypatch.setattr(
        service, "load_classifier", AsyncMock(side_effect=RuntimeError("unavailable"))
    )
    with pytest.raises(RuntimeError):
        await service.enrich_resource({"id": "map"}, "r1")
    db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_context_isolation(monkeypatch):
    enrich = AsyncMock(
        return_value={"category": "statewide", "states": [{"id": "pa", "name": "Pennsylvania"}]}
    )
    monkeypatch.setattr(service, "enrich_resource", enrich)
    assert await service.index_fields({"id": "map"}) == {}
    with service.extent_release("r1"):
        assert (await service.index_fields({"id": "map"}))["extent_release"] == "r1"
        with service.extent_release("r2"):
            assert (await service.index_fields({"id": "map"}))["extent_release"] == "r2"
        assert (await service.index_fields({"id": "map"}))["extent_release"] == "r1"
    assert await service.index_fields({"id": "map"}) == {}


@pytest.mark.asyncio
async def test_release_change_cannot_modify_populated_index():
    es = MagicMock()
    es.indices.get_mapping = AsyncMock(
        return_value={
            "index": {
                "mappings": {
                    "_meta": {"extent_release": "r1", "extent_classifier_version": VERSION}
                }
            }
        }
    )
    es.count = AsyncMock(return_value={"count": 1})
    with pytest.raises(RuntimeError, match="fresh atomic"):
        await service.prepare_index(es, "index", "r2")


@pytest.mark.asyncio
async def test_readiness_requires_all_documents():
    es = MagicMock()
    es.indices.get_mapping = AsyncMock(
        return_value={"index": {"mappings": {"_meta": {"extent_release": "r1"}}}}
    )
    es.indices.put_mapping = AsyncMock()
    es.count = AsyncMock(return_value={"count": 1})
    with pytest.raises(RuntimeError, match="Incomplete"):
        await service.validate_index(es, "index")
    es.indices.put_mapping.assert_not_called()
    es.count.return_value = {"count": 0}
    await service.validate_index(es, "index")
    assert es.indices.put_mapping.call_args.kwargs["body"]["_meta"]["extent_ready"]
