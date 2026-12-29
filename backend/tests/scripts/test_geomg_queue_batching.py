import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from scripts import project_geomg_edits as projector


@pytest.fixture(autouse=True)
def sitemap_invalidation(monkeypatch):
    monkeypatch.setattr(projector, "invalidate_sitemap", AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("search_status", [200, 503])
async def test_unpublished_verification_waits_for_both_reads(search_status):
    started = {"GET": asyncio.Event(), "POST": asyncio.Event()}

    async def respond(request):
        method = request.method
        started[method].set()
        await asyncio.wait_for(started["POST" if method == "GET" else "GET"].wait(), timeout=2)
        if method == "GET":
            return httpx.Response(404)
        return httpx.Response(search_status, json={"data": []})

    async with httpx.AsyncClient(
        base_url="http://candidate", transport=httpx.MockTransport(respond)
    ) as client:
        check = projector.visible(client, "record", 3, accessible=False, listed=False)
        if search_status == 200:
            assert await check
        else:
            with pytest.raises(httpx.HTTPStatusError):
                await check


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direct_status, in_search, delivered",
    [(200, False, True), (200, True, False), (404, False, False)],
)
async def test_published_suppressed_resource_needs_direct_access_and_no_search_hit(
    monkeypatch, direct_status, in_search, delivered
):
    row = {
        "resource_id": "hidden",
        "resource_version": 3,
        "publication_state": "published",
        "gbl_suppressed_b": True,
        "deleted_at": None,
        "lease": 1,
    }
    record = {"id": "hidden", "meta": {"catalogVersion": 3}}

    async def respond(request):
        if request.method == "GET":
            return httpx.Response(direct_status, json={"data": record})
        return httpx.Response(200, json={"data": [record] if in_search else []})

    db = AsyncMock()
    monkeypatch.setattr(projector, "database", db)
    monkeypatch.setenv("ELASTICSEARCH_INDEX", "test")
    monkeypatch.setattr(projector, "es", AsyncMock())
    projector.es.get.return_value = {"_source": {"lock_version": 3}}
    async with httpx.AsyncClient(
        base_url="http://candidate", transport=httpx.MockTransport(respond)
    ) as client:
        await projector.finish_record(client, row, prepared=True)
    assert db.execute.await_args.args[0].compile().params["delivered"] is delivered


@pytest.mark.asyncio
@pytest.mark.parametrize("staff, size", [(False, 8), (True, 1), (True, 8)])
async def test_batch_shares_preparation_and_preserves_each_receipt(monkeypatch, staff, size):
    rows = [
        {
            "resource_id": str(i),
            "resource_version": 3,
            "staff_edit": staff,
            "publication_state": "published",
            "gbl_suppressed_b": False,
            "deleted_at": None,
            "lease": i,
        }
        for i in range(size)
    ]
    db = Mock()
    db.fetch_one = AsyncMock(return_value=rows[0])
    db.fetch_all = AsyncMock(return_value=rows[1:])
    db.transaction.return_value = AsyncMock()
    db.execute = AsyncMock()
    monkeypatch.setattr(projector, "database", db)
    monkeypatch.setenv("RESOURCE_REPRESENTATION_CACHE_VERSION", "test")
    for method in (
        "sync_relationships_for_resource_ids",
        "index_changed_resources",
        "refresh_cache_for_changed_resources",
    ):
        monkeypatch.setattr(projector, method, AsyncMock(return_value={"enabled": True}))
    active = peak = 0

    async def verify(client, rid, version, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        if rid == "2":
            raise TimeoutError()
        return rid != "1"

    monkeypatch.setattr(projector, "visible", verify)
    assert await projector.deliver_one(object())
    projector.invalidate_sitemap.assert_awaited_once()
    ids = [row["resource_id"] for row in rows]
    projector.index_changed_resources.assert_awaited_once_with(ids)
    projector.sync_relationships_for_resource_ids.assert_awaited_once_with(ids)
    projector.refresh_cache_for_changed_resources.assert_awaited_once_with(
        ids, rewarm=False, warm_generated_assets=False, representation_version="test"
    )
    assert db.fetch_all.await_count == 1
    assert db.fetch_all.await_args.args[0].compile().params["staff_priority"] is staff
    assert peak == min(len(rows), projector.VERIFY_CONCURRENCY)
    receipts = [call.args[0].compile().params for call in db.execute.await_args_list]
    assert {(p["rid"], p["version"], p["lease"], p["delivered"]) for p in receipts} == {
        (r["resource_id"], 3, r["lease"], r["resource_id"] not in {"1", "2"}) for r in rows
    }


@pytest.mark.asyncio
async def test_bad_bulk_record_cannot_hold_healthy_neighbors(monkeypatch):
    rows = [
        {"resource_id": "bad", "staff_edit": False},
        {"resource_id": "good", "staff_edit": False},
    ]
    db = AsyncMock()
    db.fetch_one.return_value, db.fetch_all.return_value = rows[0], rows[1:]
    monkeypatch.setattr(projector, "database", db)
    prepare = AsyncMock(side_effect=[False, False, True])
    finish = AsyncMock()
    monkeypatch.setattr(projector, "prepare_records", prepare)
    monkeypatch.setattr(projector, "finish_record", finish)
    client = object()
    assert await projector.deliver_one(client)
    assert [c.args for c in finish.await_args_list] == [
        (client, rows[0], False),
        (client, rows[1], True),
    ]
