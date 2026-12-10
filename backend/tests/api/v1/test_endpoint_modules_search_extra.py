import json

import pytest


@pytest.fixture(autouse=True)
def disable_endpoint_cache(monkeypatch):
    from app.services import cache_service

    monkeypatch.setattr(cache_service, "ENDPOINT_CACHE", False)


@pytest.mark.asyncio
async def test_suggest_success(monkeypatch):
    from app.api.v1.endpoint_modules import search as se

    captured = {}

    class FakeSearchService:
        async def suggest(self, q, include_non_public=False):
            captured["include_non_public"] = include_non_public
            return {"data": ["a", "b"]}

    monkeypatch.setattr(se, "SearchService", lambda: FakeSearchService())
    resp = await se.suggest(q="abc", callback=None, request=None)
    assert hasattr(resp, "body")
    data = json.loads(resp.body)
    assert data.get("data") == ["a", "b"]
    assert captured["include_non_public"] is False


@pytest.mark.asyncio
async def test_search_error(monkeypatch):
    from app.api.v1.endpoint_modules import search as se

    class FakeSearchService:
        async def search(self, **kwargs):
            raise Exception("es error")

    monkeypatch.setattr(se, "SearchService", lambda: FakeSearchService())
    from starlette.datastructures import URL

    # Minimal Request-like object
    class DummyRequest:
        def __init__(self):
            self._url = URL("http://test/")
            self.query_params = ""

        @property
        def url(self):
            return self._url

    resp = await se.search(DummyRequest(), q=None, page=1, per_page=10, sort=None, callback=None)
    assert hasattr(resp, "body")
    assert resp.status_code == 500


@pytest.mark.asyncio
async def test_search_success(monkeypatch):
    from app.api.v1.endpoint_modules import search as se

    class FakeSearchService:
        async def search(self, **kwargs):
            # Minimal structure used by endpoint
            return {
                "data": [
                    {"id": "r1", "score": 0.9, "attributes": {"id": "r1"}},
                    {"id": "r2", "score": 0.8, "attributes": {"id": "r2"}},
                ],
                "meta": {"pages": {"total_count": 2, "total_pages": 1}, "suggestions": []},
                "queryTime": {},
                "included": [{"type": "agg", "id": "f"}],
            }

    # Patch DB session helpers to return simple lookups

    monkeypatch.setattr(se, "SearchService", lambda: FakeSearchService())

    class DummyRequest:
        def __init__(self):
            from starlette.datastructures import URL

            self._url = URL("http://test/search?q=a")
            self.query_params = "q=a"

        @property
        def url(self):
            return self._url

    # Patch async_session used within module to avoid real DB
    class DummySession:
        async def execute(self, *args, **kwargs):
            class R:
                def fetchall(self):
                    return []

            return R()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            pass

    monkeypatch.setattr(se, "async_session", lambda: DummySession())

    resp = await se.search(DummyRequest(), q="a", page=1, per_page=10, sort=None, callback=None)
    assert hasattr(resp, "body")


@pytest.mark.asyncio
async def test_suggest_jsonp(monkeypatch):
    from app.api.v1.endpoint_modules import search as se

    captured = {}

    class FakeSearchService:
        async def suggest(self, q, include_non_public=False):
            captured["include_non_public"] = include_non_public
            return {"data": ["a"]}

    monkeypatch.setattr(se, "SearchService", lambda: FakeSearchService())

    class DummyRequest:
        def __init__(self):
            from starlette.datastructures import URL

            self._url = URL("http://test/suggest?q=a&callback=cb")

        @property
        def url(self):
            return self._url

    resp = await se.suggest(
        q="a",
        callback="cb",
        request=DummyRequest(),
        include_non_public=True,
    )
    assert hasattr(resp, "body")
    assert captured["include_non_public"] is True


@pytest.mark.asyncio
async def test_matching_metadata_survives_get_and_post(monkeypatch):
    from unittest.mock import AsyncMock

    from starlette.requests import Request

    from app.api.v1.endpoint_modules import search as se

    matching = {"mode": "partial_terms", "broadened": True, "version": "v2"}
    service = se.SearchService()
    monkeypatch.setattr(
        service,
        "search",
        AsyncMock(
            return_value={
                "data": [],
                "meta": {"pages": {"total_count": 0, "total_pages": 0}, "matching": matching},
            }
        ),
    )
    monkeypatch.setattr(se, "SearchService", lambda: service)
    monkeypatch.setattr(se, "ENDPOINT_CACHE", False)
    monkeypatch.setenv("SEARCH_RELEVANCE_VERSION", "legacy")
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/search",
            "query_string": b"q=Minneapolis+streetcar",
            "headers": [],
            "scheme": "http",
            "server": ("test", 80),
        }
    )
    get = await se.search(
        request,
        q="Minneapolis streetcar",
        page=1,
        per_page=10,
        sort=None,
        search_field=None,
        fields=None,
        facets=None,
        meta=True,
        format=None,
        callback=None,
        adv_q=None,
        include_filter_operator="or",
        include_non_public=False,
    )
    post = await se.search_post(request, {"q": "Minneapolis streetcar"})
    assert get.status_code == post.status_code == 200
    assert json.loads(get.body)["meta"]["matching"] == matching
    assert json.loads(post.body)["meta"]["matching"] == matching


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "post"])
async def test_search_rejects_pages_beyond_result_window(method, monkeypatch):
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.api.v1.endpoint_modules import search as se

    monkeypatch.setenv("SEARCH_RELEVANCE_VERSION", "legacy")
    monkeypatch.setattr(se, "SEARCH_RESULT_CACHE_ENABLED", False)
    search = AsyncMock()
    monkeypatch.setattr(se.es, "search", search)
    app = FastAPI()
    app.include_router(se.router)
    params = {"page": 747, "per_page": 20}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await (
            client.get("/search", params=params)
            if method == "get"
            else client.post("/search", json=params)
        )
    assert response.status_code == 422
    assert "10,000" in response.json()["detail"]
    search.assert_not_awaited()
