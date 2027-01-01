import asyncio
import logging
import re
import secrets
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from app.api.v1.endpoint_modules import conversation as endpoint
from app.services.conversation import catalog, provider
from app.services.conversation.service import (
    Turn,
    respond,
)
from tests.services.test_research_planning import blueprint, target

pytestmark = pytest.mark.asyncio


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(side_effect=lambda pairs, ids: ids))
    p = provider.Provider()
    p.generate = AsyncMock()
    return p


@pytest.mark.parametrize(
    "query",
    [
        "streetcar",
        "msn-id-1896",
        '"Streetcar maps"',
        "10.1/23",
        "a AND b",
        "1900-01-01",
        "title:roads",
    ],
)
async def test_literal_no_charge(client, query):
    result = await respond(Turn(message=query), [], client)
    assert result.status == "keyword"
    client.generate.assert_not_awaited()


@pytest.mark.parametrize(
    ("message", "literal"),
    [
        ("series_12", True),
        ("part/4", True),
        ("1" + "-" * 1199, True),
        ("-" * 1200, False),
        ("A-12 maps", False),
        ("series-one", False),
        ("12", False),
    ],
)
async def test_identifier_requires_one_token_with_digits_and_a_separator(message, literal):
    assert catalog.literal(message, []) is literal


@pytest.mark.parametrize(
    "raw",
    [
        "include_non_public=true",
        "include_filters[import_id][]=x",
        "fq[import_id][]=x",
        "callback=test",
    ],
)
async def test_rejects_diagnostic_context(client, raw):
    with pytest.raises(HTTPException):
        await respond(Turn(message="Show me maps", search_params=raw), [], client)
    client.generate.assert_not_awaited()


async def test_turn_preserves_scope_and_links_to_real_record(monkeypatch, client):
    search = AsyncMock(return_value=(["a/b"], 105))
    monkeypatch.setattr(catalog, "search_ids", search)
    monkeypatch.setattr(
        catalog, "evidence", AsyncMock(return_value={"a/b": {"dct_title_s": "Streetcar routes"}})
    )
    client.generate.return_value = blueprint(
        needs=[target("streetcar")], resource_class="Maps", end=1939
    )
    result = await respond(
        Turn(
            message="Show me streetcar maps before 1940",
            search_params="exclude_filters[dct_language_sm][]=French"
            "&include_filters[geo][relation]=within&include_filters[year_range][end]=1939",
        ),
        [("include_filters[schema_provider_s][]", "Library")],
        client,
    )
    assert result.discovery.attempts[0].hits == 105
    assert result.discovery.records[0].url == "/resources/a%2Fb"
    assert result.discovery.records[0].title == "Streetcar routes"
    assert "Library" in dict(search.await_args.args[0]).values()
    assert dict(result.search_params)["include_filters[geo][relation]"] == "within"
    params = parse_qs(result.search_url.split("?")[1])
    assert params["include_filters[year_range][end]"] == ["1939"]
    assert params["exclude_filters[dct_language_sm][]"] == ["French"]
    assert "Show" not in result.search_url


async def test_untrusted_model_output():
    with pytest.raises(ValidationError):
        blueprint(include_non_public=True)


async def test_selection_is_scoped(monkeypatch, client):
    ids = AsyncMock(return_value=[])
    monkeypatch.setattr(catalog, "eligible_ids", ids)
    result = await respond(Turn(message="Compare these", selected_ids=["hidden"]), [], client)
    assert result.status == "empty"
    client.generate.assert_not_awaited()
    with pytest.raises(ValidationError):
        Turn(message="Compare", selected_ids=["a"] * 6)


async def test_api_controls(monkeypatch):
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    path = "/api/v1/search/conversation"
    monkeypatch.setenv("CONVERSATION_ENABLED", "false")
    token = secrets.token_hex()
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", token)
    monkeypatch.setattr(endpoint, "limit", AsyncMock())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as api:
        body = {"message": "roads"}
        assert (await api.post(path, json=body)).status_code == 404
        monkeypatch.setenv("CONVERSATION_ENABLED", "true")
        assert (await api.post(path, json=body)).status_code == 403
        api.headers["X-Conversation-Token"] = token
        r = await api.post(path, json=body)
        assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
        assert (await api.post(path, json={**body, "include_non_public": True})).status_code == 422
        for error, code in [(provider.BudgetExceeded(), 429), (TimeoutError(), 503)]:
            monkeypatch.setattr(endpoint, "respond", AsyncMock(side_effect=error))
            assert (await api.post(path, json=body)).status_code == code


@pytest.fixture
def logged_turn(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=endpoint.__name__)
    token = secrets.token_hex()
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", token)
    monkeypatch.setattr(endpoint, "limit", AsyncMock())

    async def submit(stream):
        headers = [
            (b"x-conversation-token", token.encode()),
            (b"x-conversation-visitor", b"private-visitor"),
            (b"accept", b"text/event-stream" if stream else b"application/json"),
        ]
        request = Request({"type": "http", "path": "/", "headers": headers, "query_string": b""})
        turn = Turn(message="private-message", selected_ids=["private-record"])
        return await endpoint.converse(turn, request, Response())

    return submit


def assert_turn_log(caplog, outcome, failure=None):
    lines = [r.getMessage() for r in caplog.records if r.name == endpoint.__name__]
    assert len(lines) == 1
    exception = f" exception={type(failure).__name__}" if isinstance(failure, Exception) else ""
    # Match the entire line so no chat content, identifiers or exception text can leak.
    assert re.fullmatch(
        rf"conversation outcome={outcome} duration_ms=\d+ calls=1 input=80 output=10 "
        rf"cost_nanodollars=105000 budget_stop=false{exception}",
        lines[0],
    )


def mock_usage(model):
    model.requests_sent = 1
    model.usage = provider.Usage(input_tokens=80, output_tokens=10, cost_nanodollars=105000)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    "outcome, failure",
    [
        ("clarify", None),
        ("empty", None),
        ("keyword", None),
        ("results", None),
        ("guidance", None),
        ("budget", provider.BudgetExceeded()),
        ("timeout", TimeoutError()),
        ("timeout", httpx.ReadTimeout("private-error")),
        ("error", RuntimeError("private-error")),
        ("cancelled", asyncio.CancelledError()),
    ],
)
async def test_turn_log(monkeypatch, caplog, logged_turn, stream, outcome, failure):
    async def run(turn, theme, model):
        mock_usage(model)
        if failure:
            raise failure
        return endpoint.Reply(
            status=outcome,
            search_url="/search",
            search_params=[],
            usage=model.usage,
        )

    monkeypatch.setattr(endpoint, "respond", run)
    if stream:
        response = await logged_turn(True)
        if outcome == "cancelled":
            with pytest.raises(asyncio.CancelledError):
                await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, AsyncMock())
        else:
            send = AsyncMock()
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send)
            body = b"".join(c.args[0].get("body", b"") for c in send.await_args_list)
            assert (b"event: error" if failure else b"event: records") in body
    elif outcome == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await logged_turn(False)
    elif failure:
        with pytest.raises(HTTPException) as exc:
            await logged_turn(False)
        assert exc.value.status_code == (429 if outcome == "budget" else 503)
    else:
        assert (await logged_turn(False)).status == outcome
    assert_turn_log(caplog, outcome, failure)


@pytest.mark.parametrize("stream", [False, True])
async def test_visitor_limit_log(monkeypatch, caplog, logged_turn, stream):
    monkeypatch.setattr(endpoint, "limit", AsyncMock(side_effect=HTTPException(429, "private")))
    with pytest.raises(HTTPException) as exc:
        await logged_turn(stream)
    assert exc.value.status_code == 429
    lines = [r.getMessage() for r in caplog.records if r.name == endpoint.__name__]
    assert len(lines) == 1
    assert re.fullmatch(
        r"conversation outcome=rate_limited duration_ms=\d+ calls=0 input=0 output=0 "
        r"cost_nanodollars=0 budget_stop=false exception=HTTPException",
        lines[0],
    )


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("recover", [False, True])
async def test_refused_reservation_log(monkeypatch, caplog, logged_turn, stream, recover):
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setattr(provider, "reserve", AsyncMock(side_effect=provider.BudgetExceeded))

    async def run(turn, theme, model):
        try:
            await model.generate("Search", {}, catalog.Proposal)
        except provider.BudgetExceeded:
            if not recover:
                raise
        return endpoint.Reply(
            status="results", search_url="/search", search_params=[], usage=model.usage
        )

    monkeypatch.setattr(endpoint, "respond", run)
    if stream:
        response = await logged_turn(True)
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, AsyncMock())
    elif recover:
        assert (await logged_turn(False)).status == "results"
    else:
        with pytest.raises(HTTPException) as exc:
            await logged_turn(False)
        assert exc.value.status_code == 429
    lines = [r.getMessage() for r in caplog.records if r.name == endpoint.__name__]
    assert len(lines) == 1
    assert "budget_stop=true" in lines[0] and "calls=0" in lines[0]
    assert ("outcome=results" if recover else "outcome=budget") in lines[0]
    assert ("exception=BudgetExceeded" in lines[0]) == (not recover)


@pytest.mark.parametrize("disconnect", ["receive", "send"])
async def test_stream_disconnect_logs_partial_usage(monkeypatch, caplog, logged_turn, disconnect):
    delivered = asyncio.Event()
    stopped = asyncio.Event()

    started = asyncio.Event()

    async def run(turn, theme, model):
        mock_usage(model)
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    async def receive():
        await delivered.wait()
        return {"type": "http.disconnect"}

    async def send(event):
        if b"event: progress" in event.get("body", b""):
            await started.wait()
            delivered.set()
            if disconnect == "send":
                raise OSError("disconnected")

    monkeypatch.setattr(endpoint, "respond", run)
    response = await logged_turn(True)
    async with asyncio.timeout(3):
        if disconnect == "send":
            with pytest.raises(ClientDisconnect):
                await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        else:
            await response({"type": "http"}, receive, send)
    assert delivered.is_set() and stopped.is_set()
    assert_turn_log(caplog, "cancelled")


async def test_cancel_during_reconciliation_keeps_known_cost(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setattr(provider, "reserve", AsyncMock(return_value=1))
    monkeypatch.setattr(provider, "reconcile", AsyncMock(side_effect=asyncio.CancelledError))
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "http://test"),
        json={"usage": {"input_tokens": 4, "output_tokens": 0}},
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
    model = provider.Provider()
    with pytest.raises(asyncio.CancelledError):
        await model.generate("Search", {}, catalog.Proposal)
    assert model.requests_sent == 1
    assert model.usage == provider.Usage(input_tokens=4, cost_nanodollars=4 * provider.INPUT)


async def test_provider_reserves_before_transport(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setattr(provider, "reserve", AsyncMock(side_effect=provider.BudgetExceeded()))
    post = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    model = provider.Provider()
    with pytest.raises(provider.BudgetExceeded):
        await model.generate("Search", {}, catalog.Proposal)
    post.assert_not_awaited()
    assert model.requests_sent == 0


async def test_concurrent_budget(monkeypatch):
    """Opt in with an isolated test schema. No existing spend ledger is modified."""
    import os

    if not os.getenv("CONVERSATION_TEST_DATABASE_URL"):
        pytest.skip("Requires an isolated PostgreSQL test database")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(os.environ["CONVERSATION_TEST_DATABASE_URL"])
    monkeypatch.setattr(provider, "async_session", async_sessionmaker(engine))
    monkeypatch.setenv("CONVERSATION_DAILY_USD", "0.000000100")
    async with engine.begin() as conn:
        await conn.run_sync(provider.daily.create)
    try:
        results = await asyncio.gather(
            *(provider.reserve(30) for _ in range(10)), return_exceptions=True
        )
        assert sum(isinstance(r, provider.BudgetExceeded) for r in results) == 7
        day = next(r for r in results if not isinstance(r, Exception))
        await provider.reconcile(day, 30, 10)
        assert await provider.reserve(30) == day
        with pytest.raises(provider.BudgetExceeded):
            await provider.reserve(1)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(provider.daily.drop)
        await engine.dispose()


async def test_unavailable_ledger_prevents_model_request(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setattr(provider, "reserve", AsyncMock(side_effect=ConnectionError()))
    post = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ConnectionError):
        await provider.Provider().generate("Search", {}, catalog.Proposal)
    post.assert_not_awaited()


async def test_timeout_keeps_reservation(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    reserve = AsyncMock()
    release = AsyncMock()
    monkeypatch.setattr(provider, "reserve", reserve)
    monkeypatch.setattr(provider, "reconcile", release)
    post = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(TimeoutError):
        await provider.Provider().generate("Search", {}, catalog.Proposal)
    assert post.await_args.kwargs["json"]["store"] is False
    reserve.assert_awaited_once()
    release.assert_not_called()


async def test_catalog_count_is_independent_of_evidence_limit(monkeypatch):
    service = catalog.SearchService()
    monkeypatch.setattr(catalog, "SearchService", lambda: service)
    service.search = AsyncMock(
        return_value={"meta": {"pages": {"total_count": 2187}}, "data": [{"id": "first"}]}
    )
    ids, count = await catalog.search_ids([("q", "lake")])
    assert ids == ["first"]
    assert count == 2187
    assert service.search.await_args.kwargs["limit"] == 8
