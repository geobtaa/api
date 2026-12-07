from unittest.mock import AsyncMock

import httpx
import pytest

from scripts import project_geomg_edits as projector


def test_verification_requires_dedicated_key_and_configured_origin(monkeypatch):
    origin = "http://geospatial-api-alpha-v2:8000"
    monkeypatch.setenv("BTAA_GEOSPATIAL_API_KEY", "portal-key")
    monkeypatch.delenv("GEOMG_API_KEY", raising=False)
    monkeypatch.setattr(projector.Path, "read_text", lambda self: "mounted-key\n")
    assert projector.geomg_api_headers(origin)["X-API-Key"] == "mounted-key"
    monkeypatch.setenv("GEOMG_API_KEY", "geomg-key")
    assert projector.geomg_api_headers(origin) == {
        "X-API-Key": "geomg-key",
        "X-BTAA-Client-Name": "GEOMG",
    }
    for untrusted in (origin + ".example.test", "https://example.test"):
        with pytest.raises(ValueError, match="origin"):
            projector.geomg_api_headers(untrusted)


@pytest.mark.asyncio
async def test_visible_requires_current_detail_search_and_index(monkeypatch):
    doc = {"id": "record", "meta": {"catalogVersion": 3}}

    async def response(req):
        assert req.headers["X-API-Key"] == "geomg-key"
        assert req.headers["X-BTAA-Client-Name"] == "GEOMG"
        return httpx.Response(200, json={"data": doc if req.method == "GET" else [doc]})

    es = AsyncMock()
    monkeypatch.setattr(projector, "es", es)
    monkeypatch.setenv("ELASTICSEARCH_INDEX", "geomg_alpha_test")
    origin = "http://geospatial-api-alpha-v2:8000"
    monkeypatch.setenv("GEOMG_API_KEY", "geomg-key")
    async with httpx.AsyncClient(
        base_url=origin,
        headers=projector.geomg_api_headers(origin),
        transport=httpx.MockTransport(response),
    ) as client:
        es.get.return_value = {"_source": {"lock_version": 2}}
        assert not await projector.visible(client, "record", 3, published=True, searchable=True)
        es.get.return_value = {"_source": {"lock_version": 3}}
        assert await projector.visible(client, "record", 3, published=True, searchable=True)
        assert not await projector.visible(client, "record", 4, published=True, searchable=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("secret", ["mounted-key\n", "\n"])
async def test_queue_startup_uses_mounted_identity(monkeypatch, secret):
    origin = "http://geospatial-api-alpha-v2:8000"
    monkeypatch.setenv("KAMAL_DEST", "dev2")
    monkeypatch.setenv("GEOMG_V2_ENABLED", "true")
    monkeypatch.setenv("ELASTICSEARCH_INDEX", "geomg_alpha_test")
    monkeypatch.setenv("GEOMG_CANDIDATE_API_ORIGIN", origin)
    monkeypatch.delenv("GEOMG_PROJECTION_BASELINE_END", raising=False)
    monkeypatch.delenv("GEOMG_API_KEY", raising=False)
    monkeypatch.setenv("BTAA_GEOSPATIAL_API_KEY", "unrelated-portal-key")
    monkeypatch.setattr(projector.Path, "read_text", lambda path: secret)
    database = AsyncMock()
    database.fetch_val.return_value = True
    monkeypatch.setattr(projector, "database", database)
    # End the continuous worker after it hands its configured client to the queue.
    deliver = AsyncMock(side_effect=StopAsyncIteration)
    monkeypatch.setattr(projector, "deliver_one", deliver)

    if secret.strip():
        with pytest.raises(StopAsyncIteration):
            await projector.main()
        client, _ = deliver.await_args.args
        assert str(client.base_url) == origin
        assert client.headers["X-API-Key"] == secret.strip()
        assert client.headers["X-BTAA-Client-Name"] == "GEOMG"
    else:
        with pytest.raises(ValueError, match="key is empty"):
            await projector.main()
        deliver.assert_not_awaited()
    database.disconnect.assert_awaited_once()
