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


def test_plan_preserves_literal_constraints_and_discards_removed_terms():
    p = research.Plan.model_construct(
        needs=[research.Need(term="harbor charts", retries=["harbor", "charts"])],
        keywords="harbor charts",
        alternatives=[],
        action="refine",
        subject_changed=False,
        access="Public",
        file_format="TIFF",
        resource_class="Imagery",
        method="historical",
        place=None,
    )
    plan = research.adjust(
        p, [("q", "harbor")], "Try charts without requiring the word harbor", None
    )
    assert plan.keywords == "charts" and plan.needs[0].retries == []
    assert plan.file_format is plan.access is plan.resource_class is None
    explicit = research.normalize(p, "I need public TIFF imagery")
    assert (explicit.access, explicit.file_format, explicit.resource_class) == (
        "Public",
        "TIFF",
        "Imagery",
    )
    assert research.clean("housing share 25%", "") == "housing share"


@pytest.mark.asyncio
async def test_layers_retry_independently_preserving_scope(monkeypatch):
    from types import SimpleNamespace

    filters = [(catalog.SPATIAL, "Indiana"), (catalog.YEAR + "[start]", "2000")]
    theme = [("fq[language][]", "English")]
    seen = {}

    async def fake(scope, visual, provider, emit, *, experiment, kind):
        q = dict(scope)["q"]
        assert all(pair in scope for pair in filters + theme)
        seen[q] = experiment
        ids = {"schools": ["a", "b", "c"], "bike paths": ["d", "b"]}.get(q, [])
        return research.Results(
            ids,
            len(ids),
            {i: {"dct_title_s": q} for i in ids},
            len(ids),
            len(ids),
            {},
            [],
            [],
            "",
            ids,
            [],
        )

    monkeypatch.setattr(research, "retrieve", fake)
    save = AsyncMock(return_value="token")
    monkeypatch.setattr(sets, "save", save)
    plan = SimpleNamespace(
        needs=[
            research.Need(term="schools", retries=["unused"]),
            research.Need(term="cycleways", retries=["bike paths", "unused"]),
        ]
    )
    result, pairs, steps = await research.orchestrate(
        [("q", "schools")] + filters, theme, plan, "", None, "reader", None
    )
    assert seen == {"schools": True, "cycleways": False, "bike paths": False}
    assert dict(pairs)["q"] == "schools OR bike paths"
    assert [s.count for s in steps] == [3, 2]
    assert list(result.records) == ["a", "d", "b", "c"]
    assert result.total == 4 and result.token == "token" and result.catalog_total is None
    save.assert_awaited_once_with("reader", "schools OR bike paths", result.ids)


def test_local_coverage_ranking_and_conflicting_counties():
    from app.services.conversation import geography

    scope = [("geo_label", "Franklin County, Ohio, United States")]
    pool = {
        "other": {"dct_title_s": "Franklin County, Pennsylvania"},
        "neighbor": {"dct_title_s": "Madison County", "dct_spatial_sm": "Ohio"},
        "state": {"dct_title_s": "Ohio land use", "dct_spatial_sm": "Ohio"},
        "local": {"dct_title_s": "Parcel boundaries", "dct_spatial_sm": "Ohio--Franklin County"},
    }
    checked = geography.verify(pool, scope)
    assert list(checked) == ["state", "local"]
    assert "coverage_note" in checked["state"] and "coverage_note" not in checked["local"]


@pytest.mark.asyncio
async def test_external_filter_checks_locality_without_sending_it(monkeypatch):
    from app.services.conversation.guidance import Destination

    hits = [
        Destination(title=name, url="https://www.loc.gov/", detail="", retrieved=True)
        for name in ["Salem, Massachusetts", "Portland, Oregon", "Salem, Oregon"]
    ]
    search = AsyncMock(return_value=hits)
    monkeypatch.setattr(external, "CACHE", {})
    monkeypatch.setattr(external, "search", search)
    for city in ("Salem", "Portland"):
        result = await external.lookup(
            [("q", "roads private name"), ("geo_label", city + ", Oregon, United States")]
        )
        assert {r.title for r in result} == {city + ", Oregon"}
    for call in search.await_args_list:
        assert call.args[1:] == ("roads", "Oregon", "1900", "2100")


def test_complete_examples_keeps_citations_for_each_layer():
    rows = {"a": {"dct_title_s": "Trains"}, "b": {"dct_title_s": "Bus stops"}}
    first = service.Citation(
        id="a",
        title="Trains",
        url="/resources/a",
        field="dct_title_s",
        excerpt="Trains",
        preview="image",
    )
    text, refs = service.complete_examples(
        "Trains [1]", [first], rows, ["a", "b"], {}, "trains OR bus stops", [["a"], ["b"]]
    )
    assert [r.id for r in refs] == ["a", "b"]
    assert text.endswith("Bus stops [2]")


def test_retries_keep_the_subject_and_require_suitable_material():
    assert not research.substantive("county tables")
    assert research.substantive("county forests")
    assert research.required_kind("aerial photographs")
    assert research.required_kind("building outlines")
    assert not research.required_kind("city plans")
    assert (
        research.workflow("historical", "Which tables contain county counts?")
        == research.METHODS["measure"]
    )


@pytest.mark.asyncio
async def test_earlier_reference_reloads_authorized_evidence(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    p = research.Plan.model_construct(
        action="compare",
        subject_changed=False,
        reference_turn=2,
        references=[2],
        needs=[],
        file_format=None,
        access=None,
        keywords=None,
        alternatives=[],
        resource_class=None,
        method="change",
        feature_name=None,
        place=None,
        start=None,
        end=None,
        remove=[],
    )
    model = provider.Provider()
    summary = service.GroundedSummary(
        visual_ids=[],
        visual_answer=None,
        suggestions=[],
        claims=[
            service.GroundedClaim(
                statement="Surveyed in 1905",
                record_id="b",
                field="dct_description_sm",
                quote="Surveyed in 1905",
            )
        ],
    )
    model.generate = AsyncMock(side_effect=[p, summary])
    eligible = AsyncMock(return_value=["b"])
    monkeypatch.setattr(catalog, "eligible_ids", eligible)
    monkeypatch.setattr(
        catalog,
        "evidence",
        AsyncMock(
            return_value={
                "b": {"dct_title_s": "Town plan 1910", "dct_description_sm": "Surveyed in 1905"}
            }
        ),
    )
    # Keep the detailed public-row lookup consistent with the synthetic catalog.
    monkeypatch.setattr(
        service.inspection, "details", AsyncMock(return_value=({"b": {}}, {"b": []}))
    )
    monkeypatch.setattr(research, "passages", AsyncMock(return_value=({}, [])))
    monkeypatch.setattr(service.catalog_previews, "for_records", lambda ids: {})
    turn = service.Turn(
        message="What is the survey date on the second map from the first answer?",
        mode="ask",
        search_params="q=town",
        history=[
            service.Exchange(question="Town maps?", answer="Old answer", citation_ids=["a", "b"]),
            service.Exchange(question="Others?", answer="New answer", citation_ids=["c"]),
        ],
    )
    result = await service.respond(turn, [], model)
    assert eligible.await_args.args[1] == ["b"]
    assert result.answer == "Surveyed in 1905 [1]"
    assert result.citations[0].id == "b"


def test_older_layer_cannot_establish_present_day_conditions():
    row = {"dct_title_s": "Forest cover (2001)", "dct_description_sm": "Land cover"}
    summary = service.GroundedSummary(
        visual_ids=[],
        visual_answer=None,
        suggestions=[],
        claims=[
            service.GroundedClaim(
                statement="For present-day forest cover use this map.",
                record_id="old",
                field="dct_description_sm",
                quote="Land cover",
            )
        ],
    )
    text, refs = service.cited(summary, {"old": row})
    assert "older source" in text and "present-day" not in text
    assert refs[0].excerpt == row["dct_title_s"]
