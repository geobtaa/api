import asyncio
import hashlib
import json
import subprocess
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, Request

from app.api.v1.endpoint_modules import conversation
from app.services.conversation import assets, catalog, external, provider, research, service, sets


def test_grounding_requires_exact_quote_and_rejects_invented_numbers():
    record = {"dct_title_s": "Hog inventory 2022", "field · HEAD": "Count of hogs"}

    def claim(statement, quote):
        return service.GroundedClaim(
            statement=statement, quote=quote, record_id="1", field="field · HEAD"
        )

    summary = service.GroundedSummary(
        claims=[
            claim("Cattle", "Count of cattle"),
            claim("30 hogs", "Count of hogs"),
            claim("Hog count", "Count of hogs"),
        ],
        visual_ids=[],
        visual_answer=None,
        suggestions=[],
    )
    text, citations = service.cited(summary, {"1": record})
    assert text == "Hog count [1]"
    assert citations[0].excerpt == "Count of hogs"


def test_controlled_terms_and_scope():
    assert research.vocabulary("railway") == ("railroad OR railway", "transportation")
    assert research.vocabulary("railway accident")[0] == "railway accident"
    assert external.terms([("q", "hogs alice@example.org"), (catalog.SPATIAL, "Iowa")]) == (
        "hogs",
        "Iowa",
    )
    assert external.terms([("q", "personal secret"), (catalog.SPATIAL, "secret")]) == ("", "")
    assert sets.key("a", "t", "q") != sets.key("b", "t", "q") != sets.key("b", "t", "r")


def test_staged_file_requires_permission_revision_and_page(monkeypatch, tmp_path):
    body = b"pdf"
    pdf = tmp_path / "guide.pdf"
    pdf.write_bytes(body)
    monkeypatch.setenv("CONVERSATION_STAGED_ASSETS", str(tmp_path))
    file = {
        "permitted": True,
        "source": "public",
        "distribution_id": 3,
        "file": "guide.pdf",
        "sha256": hashlib.sha256(body).hexdigest(),
        "kind": "documentation",
    }
    monkeypatch.setattr(assets, "manifest", lambda: {"3": file})
    assert not assets.approved([(3, "replaced", "")])
    rows = assets.approved([(3, "public", "")])
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess([], 0, b"Page one\fPage two"),
    )
    assert list(assets.passages({"assets": rows}))[1][1] == "Distribution 3 · p. 2 · word 1"
    pdf.write_bytes(b"updated")
    with pytest.raises(ValueError):
        list(assets.passages({"assets": rows}))


@pytest.mark.asyncio
async def test_scoped_sets(monkeypatch):
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", "pilot")
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setattr(sets, "resolve", AsyncMock(return_value=["x", "y"]))
    app = FastAPI()
    app.add_middleware(sets.ResearchResults)

    @app.get("/search")
    async def search(request: Request):
        return request.query_params.multi_items()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = "/search?research_set=abc&q=map&include_filters[dct_spatial_sm][]=Iowa"
        assert (await client.get(url)).status_code == 410
        sets.resolve.assert_not_awaited()
        r = await client.get(
            url, headers={"x-conversation-token": "pilot", "x-conversation-visitor": "user"}
        )
        sets.resolve.assert_awaited_once_with("user", "abc", "map")
        assert r.json() == [
            [catalog.SPATIAL, "Iowa"],
            ["include_filters[research_ids][]", "x"],
            ["include_filters[research_ids][]", "y"],
        ]
        assert "no-store" in r.headers["cache-control"]
        assert (await client.get("/search?q=lake")).json() == [["q", "lake"]]


@pytest.mark.asyncio
async def test_evidence_stale_and_out_of_scope(monkeypatch):
    e = research.enrichment
    rows = [
        {"_source": dict(parent=r, revision="a", version=e.REV, digest=r), "_score": 1}
        for r in ("changed", "eligible", "hidden")
    ]
    monkeypatch.setattr(e.es, "search", AsyncMock(return_value={"hits": {"hits": rows}}))
    monkeypatch.setattr(e, "vectors", lambda _: [[1]])
    monkeypatch.setattr(
        e, "inputs", lambda _: {"changed": {"revision": "b"}, "eligible": {"revision": "a"}}
    )
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(return_value=["eligible", "changed"]))
    docs, ids = await research.passages([(catalog.SPATIAL, "Iowa")], "corn")
    assert ids == ["eligible"] and len(docs["eligible"]) == 1


@pytest.mark.asyncio
async def test_official_lookup_optout_and_timeout(monkeypatch):
    monkeypatch.setenv("CONVERSATION_EXTERNAL_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    monkeypatch.setattr(external, "CACHE", {})
    monkeypatch.setattr(external, "search", AsyncMock(side_effect=TimeoutError))
    turn = service.Turn(message="Where else can I search?", mode="ask", search_params="q=hogs")
    reply = await conversation.run(turn, [], provider.Provider(), "visitor")
    assert reply.status == "guidance" and reply.external_sources
    external.search.assert_not_called()
    await conversation.run(
        turn.model_copy(update={"allow_external": True}), [], provider.Provider(), "visitor"
    )
    external.search.assert_awaited()
    assert not any(item.retrieved for item in reply.external_sources)


@pytest.mark.asyncio
async def test_stream_progress_cancellation_and_budget(monkeypatch):
    blocked = asyncio.Event()
    cancelled = asyncio.Event()

    async def pending(*args):
        blocked.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    monkeypatch.setattr(conversation, "run", pending)
    stream = conversation.events(None, [], None, "visitor")
    assert "progress" in await stream.__anext__()
    await blocked.wait()
    await stream.aclose()
    assert cancelled.is_set()
    monkeypatch.setattr(conversation, "run", AsyncMock(side_effect=provider.BudgetExceeded))
    frames = [frame async for frame in conversation.events(None, [], None, "visitor")]
    assert "budget" in json.loads(frames[-1].split("data: ")[1])["detail"]


@pytest.mark.asyncio
async def test_no_seventh_call(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    p = provider.Provider()
    p.calls = 6
    with pytest.raises(provider.BudgetExceeded):
        await p.embed(["topic"])


def test_verified_discovery_can_show_preview_without_model_quotes():
    rows = {
        "d": {"dct_title_s": "Lake Superior", "gbl_indexYear_im": "1890"},
        "x": {"dct_title_s": "Another lake"},
    }
    answer, cites = service.complete_examples("", [], rows, ["d"], {"d": "thumb"}, "Lake Superior")
    assert answer == "Lake Superior (1890) [1]" and cites[0].preview == "thumb"
    assert cites[0].excerpt == "Lake Superior"
