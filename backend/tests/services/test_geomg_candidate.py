from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.services.bridge_sync.client import BridgePage
from app.services.bridge_sync.geomg import sync_candidate
from scripts import project_geomg_edits as projector


def test_bridge_restarts_with_same_receipt_and_separate_watermark(tmp_path, monkeypatch):
    client = Mock(base_url="https://example.test/feed")
    client.fetch_page.side_effect = [
        BridgePage([{"id": "one"}], "next", True),
        BridgePage([{"id": "two"}], None, False),
        BridgePage([], None, False),
    ]
    sent = []

    def send(url, *, json, headers, **kwargs):
        sent.append(headers["Idempotency-Key"])
        if len(sent) == 1:
            raise TimeoutError()
        return Mock(
            status_code=200,
            json=lambda: {
                "batch_id": sent[-1],
                "items": [{"resource_id": r["id"], "outcome": "created"} for r in json["records"]],
            },
        )

    monkeypatch.setattr("app.services.bridge_sync.geomg.requests.post", send)

    def run(candidate="one"):
        return sync_candidate(
            client, "http://candidate/ingest", "test", tmp_path, candidate_id=candidate
        )

    with pytest.raises(TimeoutError):
        run()
    assert run()["counts"] == {"created": 2}
    assert sent[0] == sent[1] != sent[2]
    assert client.fetch_page.call_args_list[1].kwargs["cursor"] == "next"
    with pytest.raises(ValueError, match="different candidate"):
        run("two")
    assert run()["counts"] == {}
    assert client.fetch_page.call_args.kwargs["changed_since"]


@pytest.mark.asyncio
async def test_visible_requires_current_detail_search_and_index(monkeypatch):
    doc = {"id": "record", "meta": {"catalogVersion": 3}}

    async def response(req):
        return httpx.Response(200, json={"data": doc if req.method == "GET" else [doc]})

    es = AsyncMock()
    monkeypatch.setattr(projector, "es", es)
    monkeypatch.setenv("ELASTICSEARCH_INDEX", "geomg_alpha_test")
    async with httpx.AsyncClient(
        base_url="http://candidate", transport=httpx.MockTransport(response)
    ) as client:
        es.get.return_value = {"_source": {"lock_version": 2}}
        assert not await projector.visible(client, "record", 3, accessible=True, listed=True)
        es.get.return_value = {"_source": {"lock_version": 3}}
        assert await projector.visible(client, "record", 3, accessible=True, listed=True)
        assert not await projector.visible(client, "record", 4, accessible=True, listed=True)


@pytest.mark.asyncio
async def test_resource_links_allow_unlisted_records_but_keep_collections_published_only(
    monkeypatch,
):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI, Request
    from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, create_engine

    from app.api.v1.endpoint_modules import resources as routes

    table = Table(
        "resources",
        MetaData(),
        Column("id", String, primary_key=True),
        Column("publication_state", String),
        Column("lock_version", Integer),
        Column("deleted_at", String),
        Column("gbl_suppressed_b", Boolean),
    )
    monkeypatch.setattr(routes, "resources", table)
    monkeypatch.setattr(routes, "GEOMG_V2_ENABLED", True)
    engine = create_engine("sqlite://")
    table.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            table.insert(),
            [
                {"id": state, "publication_state": state, "lock_version": 1}
                for state in ("published", "draft", "unpublished", "retired")
            ],
        )
        conn.execute(
            table.insert().values(id="deleted", publication_state="unpublished", deleted_at="today")
        )
        conn.execute(
            table.insert().values(id="suppressed", publication_state="draft", gbl_suppressed_b=True)
        )
        assert set(conn.scalars(routes.direct_catalog_query(table.c.id))) == {
            "published",
            "draft",
            "unpublished",
        }
        assert conn.scalars(routes.public_catalog_query(table.c.id)).all() == ["published"]

        @asynccontextmanager
        async def session():
            yield Mock(scalar=AsyncMock(side_effect=conn.scalar))

        monkeypatch.setattr(routes, "get_async_session", session)
        app = FastAPI()
        from app.main import CrossOriginHeadersMiddleware

        monkeypatch.setenv("SEARCH_ENGINE_INDEXING_ENABLED", "true")
        app.add_middleware(CrossOriginHeadersMiddleware)
        app.include_router(routes.router)

        @app.get("/visibility/{id}")
        async def link(request: Request):
            await routes.require_visible_resource(request)
            return {"ok": True}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            for state in ("draft", "unpublished"):
                result = await client.get("/visibility/" + state)
                assert result.status_code == 200
                assert "noindex, nofollow" in result.headers["X-Robots-Tag"]
            assert "X-Robots-Tag" not in (await client.get("/visibility/published")).headers
            for path in (
                "/resources/deleted",
                "/resources/retired/links",
                "/resources/suppressed/metadata",
            ):
                assert (await client.get(path)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "noindex, found, expected", [(True, False, True), (False, False, False), (True, True, False)]
)
async def test_unlisted_projection_requires_current_page_noindex_and_no_general_hit(
    monkeypatch, noindex, found, expected
):
    doc = {"id": "record", "meta": {"catalogVersion": 3}}

    async def respond(req):
        if req.method == "GET":
            return httpx.Response(
                200,
                json={"data": doc},
                headers={"X-Robots-Tag": "noindex, nofollow"} if noindex else {},
            )
        return httpx.Response(200, json={"data": [doc] if found else []})

    es = AsyncMock()
    es.get.return_value = {"_source": {"lock_version": 3}}
    monkeypatch.setattr(projector, "es", es)
    monkeypatch.setenv("ELASTICSEARCH_INDEX", "geomg_alpha_test")
    async with httpx.AsyncClient(
        base_url="http://candidate", transport=httpx.MockTransport(respond)
    ) as client:
        assert (
            await projector.visible(
                client, "record", 3, accessible=True, listed=False, require_noindex=True
            )
            is expected
        )
        assert not await projector.visible(
            client, "record", 4, accessible=True, listed=False, require_noindex=True
        )
