import asyncio
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from pydantic import ValidationError

from app.api.v1.endpoint_modules import conversation as endpoint
from app.services.conversation import catalog, dictionary, previews, provider
from app.services.conversation.service import Claim, Summary, Turn, cited, respond

pytestmark = pytest.mark.asyncio


def plan(**values):
    return catalog.Proposal.model_validate(
        {
            "action": "discover",
            "keywords": None,
            "alternatives": [],
            "broader_topic": None,
            "feature_name": None,
            "visual_style": None,
            "visual_query": None,
            "place": None,
            "relation": None,
            "start": None,
            "end": None,
            "resource_class": None,
            "access": None,
            "file_format": None,
            "remove": [],
            "clarification": None,
            **values,
        }
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("CONVERSATION_DICTIONARY_ENABLED", raising=False)
    monkeypatch.setattr(previews, "for_records", lambda ids: {})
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


async def test_turn_preserves_scope_and_quotes_real_source(monkeypatch, client):
    search = AsyncMock(return_value=(["a/b"], 105))
    monkeypatch.setattr(catalog, "search_ids", search)
    monkeypatch.setattr(
        catalog, "evidence", AsyncMock(return_value={"a/b": {"dct_title_s": "Streetcar routes"}})
    )
    claim = Claim(record_id="a/b", field="dct_title_s", statement="Streetcar map")
    client.generate.side_effect = [
        plan(keywords="streetcar", resource_class="Maps", end=1939),
        Summary(
            visual_answer=None,
            visual_ids=[],
            claims=[
                claim,
                claim.model_copy(update={"record_id": "unknown"}),
                claim.model_copy(update={"field": "staff_notes"}),
            ],
            suggestions=["Only public maps"],
        ),
    ]
    result = await respond(
        Turn(
            message="Show me streetcar maps before 1940",
            search_params="exclude_filters[dct_language_sm][]=French&include_filters[geo][relation]=within",
        ),
        [("include_filters[schema_provider_s][]", "Library")],
        client,
    )
    assert result.total_count == 105
    assert result.answer == "Streetcar map [1]"
    assert result.citations[0].url == "/resources/a%2Fb"
    assert result.citations[0].excerpt == "Streetcar routes"
    assert "Library" in dict(search.await_args.args[0]).values()
    assert dict(result.search_params)["include_filters[geo][relation]"] == "within"
    params = parse_qs(result.search_url.split("?")[1])
    assert params["include_filters[year_range][end]"] == ["1939"]
    assert params["exclude_filters[dct_language_sm][]"] == ["French"]
    assert "Show" not in result.search_url


async def test_places_and_clarification(monkeypatch):
    place = {
        "display_name": "Springfield, Illinois",
        "min_latitude": 39,
        "max_latitude": 40,
        "min_longitude": -90,
        "max_longitude": -89,
    }
    lookup = AsyncMock(return_value={"data": [{"attributes": place}]})
    monkeypatch.setattr(catalog, "build_nominatim_search_response", lookup)
    query = plan(place="Springfield", relation="within")
    pairs, _ = await catalog.translate([], query)
    assert dict(pairs)["include_filters[geo][top_left][lat]"] == "40"
    assert catalog.arguments(pairs)["include_filters"]["geo"]["relation"] == "within"
    lookup.return_value["data"].append({"attributes": {"display_name": "Springfield, Missouri"}})
    retained, choices = await catalog.translate([("q", "old")], query)
    assert retained == [("q", "old")] and len(choices) == 2


def namesakes():
    from app.services.nominatim_service import transform_nominatim_results

    return transform_nominatim_results(
        [
            {
                "name": "Minneapolis",
                "display_name": f"Minneapolis, {region}, United States",
                "class": "boundary",
                "addresstype": kind,
                "importance": score,
                "boundingbox": bounds,
            }
            for region, kind, score, bounds in [
                ("Ottawa County, Kansas", "town", 0.463, [39.11, 39.13, -97.72, -97.69]),
                ("Hennepin County, Minnesota", "city", 0.695, [44.89, 45.05, -93.33, -93.19]),
            ]
        ],
        query="Minneapolis",
        limit=5,
        self_url="",
    )["data"]


@pytest.mark.parametrize("name", ["Minneapolis", "MPLS"])
async def test_streetcar_starter_searches_minnesota_without_blocking(monkeypatch, client, name):
    rows = namesakes()
    lookup = AsyncMock(return_value={"data": list(reversed(rows))})
    monkeypatch.setattr(catalog, "build_nominatim_search_response", lookup)
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=(["track"], 14)))
    monkeypatch.setattr(
        catalog,
        "evidence",
        AsyncMock(return_value={"track": {"dct_title_s": "Minneapolis streetcar track map"}}),
    )
    client.generate.side_effect = [
        plan(place=name, keywords="streetcar", resource_class="Maps"),
        Summary(
            visual_answer=None,
            visual_ids=[],
            claims=[Claim(statement="Streetcar track map", field="dct_title_s", record_id="track")],
            suggestions=[],
        ),
    ]
    result = await respond(
        Turn(message=f"Show me streetcar maps of {name} before 1940"), [], client
    )
    assert result.status == "answered"
    assert lookup.await_args.kwargs["query"] == "Minneapolis"
    params = dict(result.search_params)
    assert params["geo_label"] == "Minneapolis, Hennepin County, Minnesota, United States"
    assert params[catalog.GEO + "[top_left][lat]"] == "45.05"
    assert params[catalog.YEAR + "[end]"] == "1939"
    assert params[catalog.CLASS_KEY] == "Maps"
    assert params["q"] == "streetcar"


async def test_namesakes_respect_region_and_keep_close_calls_ambiguous(monkeypatch):
    rows = namesakes()
    lookup = AsyncMock(return_value={"data": rows})
    monkeypatch.setattr(catalog, "build_nominatim_search_response", lookup)
    pairs, choices = await catalog.translate(
        [(catalog.SPATIAL, "Kansas")], plan(place="Minneapolis")
    )
    assert not choices and "Kansas" in dict(pairs)["geo_label"]
    lookup.return_value = {"data": [rows[1]]}
    pairs, choices = await catalog.translate([], plan(place="Minneapolis, Kansas"))
    assert not choices and "Kansas" in dict(pairs)["geo_label"]
    assert lookup.await_args.kwargs["query"] == "Minneapolis, Kansas"
    lookup.return_value = {"data": rows}
    for rank in (0.66, 0):
        rows[1]["attributes"]["importance"] = rank
        _, choices = await catalog.translate([], plan(place="Minneapolis"))
        assert len(choices) == 2


async def test_citation_includes_supporting_description_once():
    claim = Claim(record_id="a", field="dct_format_s", statement="Black and white orthophotos")
    records = {
        "a": {
            "dct_title_s": "Photos",
            "dct_description_sm": claim.statement,
            "dct_format_s": "TIFF",
        }
    }
    _, sources = cited(
        Summary(visual_answer=None, visual_ids=[], claims=[claim], suggestions=[]), records
    )
    assert sources[0].excerpt == "TIFF · Black and white orthophotos"


async def test_untrusted_model_output():
    with pytest.raises(ValidationError):
        plan(include_non_public=True)
    for invalid in [
        plan(keywords="*:*"),
        plan(end=1800, start=1900),
        plan(place="https://example.com"),
    ]:
        with pytest.raises(ValueError):
            await catalog.translate([], invalid)
    answer, sources = cited(
        Summary(
            visual_answer=None,
            visual_ids=[],
            claims=[Claim(record_id="no", field="id", statement="invented")],
            suggestions=[],
        ),
        {},
    )
    assert not answer and not sources


async def test_selection_is_scoped(monkeypatch, client):
    ids = AsyncMock(return_value=[])
    monkeypatch.setattr(catalog, "eligible_ids", ids)
    result = await respond(Turn(message="Compare these", selected_ids=["hidden"]), [], client)
    assert result.status == "empty"
    client.generate.assert_not_awaited()
    with pytest.raises(ValidationError):
        Turn(message="Compare", selected_ids=["a"] * 6)


async def test_answer_failure_keeps_search(monkeypatch, client):
    client.generate.side_effect = [plan(keywords="roads"), TimeoutError()]
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=(["1"], 1)))
    monkeypatch.setattr(
        catalog, "evidence", AsyncMock(return_value={"1": {"dct_title_s": "Roads"}})
    )
    result = await respond(Turn(message="Where are the roads?"), [], client)
    assert result.status == "results" and result.search_url == "/search?q=roads"


async def test_api_controls(monkeypatch):
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    path = "/api/v1/search/conversation"
    monkeypatch.setenv("CONVERSATION_ENABLED", "false")
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", "test")
    monkeypatch.setattr(endpoint, "limit", AsyncMock())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as api:
        body = {"message": "roads"}
        assert (await api.post(path, json=body)).status_code == 404
        monkeypatch.setenv("CONVERSATION_ENABLED", "true")
        assert (await api.post(path, json=body)).status_code == 403
        api.headers["X-Conversation-Token"] = "test"
        r = await api.post(path, json=body)
        assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
        assert (await api.post(path, json={**body, "include_non_public": True})).status_code == 422
        for error, code in [(provider.BudgetExceeded(), 429), (TimeoutError(), 503)]:
            monkeypatch.setattr(endpoint, "respond", AsyncMock(side_effect=error))
            assert (await api.post(path, json=body)).status_code == code


async def test_provider_reserves_before_transport(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(provider, "reserve", AsyncMock(side_effect=provider.BudgetExceeded()))
    post = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(provider.BudgetExceeded):
        await provider.Provider().embed(["income"])
    post.assert_not_awaited()


async def test_dictionary_groups_by_parent():
    rows = {"a": {"parent": "1"}, "b": {"parent": "1"}, "c": {"parent": "2"}}
    keys = dictionary.fusion(["a", "c"], ["b", "c"])
    assert keys[0] == "c"
    assert dictionary.group(keys, rows) == [{"parent": "2"}, {"parent": "1"}]
    assert "wages" in dictionary.expanded("income")
    row = {"name": "A", "definition": "Income", "entry": 1, "title": "Census", "parent": "1"}
    assert dictionary.fingerprint(row) != dictionary.fingerprint({**row, "definition": "Wages"})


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
        await conn.run_sync(provider.backfills.create)
    try:
        results = await asyncio.gather(
            *(provider.reserve(30) for _ in range(10)), return_exceptions=True
        )
        assert sum(isinstance(r, provider.BudgetExceeded) for r in results) == 7
        day = next(r for r in results if not isinstance(r, Exception))
        await provider.reconcile(day, 30, 10)
        assert await provider.reserve(30) == day
        with pytest.raises(provider.BudgetExceeded):
            await provider.reserve(1, True)
        monkeypatch.setenv("CONVERSATION_BACKFILL_USD", "0.000000050")
        await provider.reserve(50, True)
        with pytest.raises(provider.BudgetExceeded):
            await provider.reserve(1, True)
        with pytest.raises(provider.BudgetExceeded):
            await provider.reserve(1)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(provider.daily.drop)
            await conn.run_sync(provider.backfills.drop)
        await engine.dispose()


async def test_year_refinement_and_exact_location(monkeypatch):
    same = {"min_latitude": 40, "max_latitude": 44, "min_longitude": -96, "max_longitude": -90}
    lookup = AsyncMock(
        return_value={
            "data": [
                {"attributes": dict(same, display_name=name)}
                for name in ("Iowa, United States", "Iowa County, United States")
            ]
        }
    )
    monkeypatch.setattr(catalog, "build_nominatim_search_response", lookup)
    pairs, choices = await catalog.translate(
        [(catalog.YEAR + "[start]", "1900")],
        plan(place="Iowa", keywords="streetcar maps", resource_class="Maps", end=1939),
    )
    assert not choices
    assert dict(pairs)["q"] == "streetcar"
    assert dict(pairs)[catalog.YEAR + "[start]"] == "1900"
    assert dict(pairs)["geo_label"] == "Iowa, United States"
    pairs, _ = await catalog.translate(
        [], plan(place="Iowa", keywords="Iowa maps", resource_class="Maps")
    )
    assert dict(pairs)["q"] == ""
    assert dict(pairs)["geo_label"] == "Iowa, United States"


async def test_dictionary_only_uses_visible_hashes(monkeypatch):
    row = {"parent": "published", "name": "A", "title": "Census", "definition": "Household income"}
    monkeypatch.setattr(
        dictionary,
        "snapshot",
        AsyncMock(return_value={"public-hash": row, "hidden-hash": dict(row, parent="draft")}),
    )
    monkeypatch.setattr(dictionary, "eligible_ids", AsyncMock(return_value=["published"]))
    scope = [("include_filters[dct_accessRights_s][]", "Public")]
    rows = await dictionary.scoped_rows(scope)
    assert rows == {"public-hash": row}
    assert not any("notes" in k for k in catalog.EVIDENCE_FIELDS)


async def test_unavailable_ledger_prevents_model_request(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(provider, "reserve", AsyncMock(side_effect=ConnectionError()))
    post = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ConnectionError):
        await provider.Provider().generate("Search", {}, catalog.Proposal)
    post.assert_not_awaited()


async def test_timeout_keeps_reservation(monkeypatch):
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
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


@pytest.mark.parametrize(
    "message,start,end",
    [
        ("Only before 1940", None, 1939),
        ("After 1900 and before 1940", 1901, 1939),
        ("Find maps from 1890 through 1920", 1890, 1920),
        ("Pre-1940 maps", None, 1939),
        ("Between 1870 and 1890", 1870, 1890),
        ("Not before 1940", None, 1940),
    ],
)
async def test_inclusive_bounds(message, start, end):
    result = catalog.explicit_bounds(message, plan(end=1940))
    assert (result.start, result.end) == (start, end)


@pytest.mark.parametrize("message", ["Only ones before 1940", "Just those from 1910 to 1939."])
async def test_date_only_follow_up_keeps_current_search(message):
    current = [
        ("q", "streetcar"),
        ("geo_label", "Minneapolis"),
        ("include_filters[gbl_resourceClass_sm][]", "Maps"),
    ]
    proposal = plan(action="refine", keywords="", remove=["place", "class"])
    pairs, _ = await catalog.translate(current, catalog.explicit_bounds(message, proposal))
    assert pairs[: len(current)] == current
    assert dict(pairs)[catalog.YEAR + "[end]"] == "1939"


async def test_new_topic_with_year_still_changes_search():
    proposal = catalog.explicit_bounds("Only railways before 1940", plan(keywords="railways"))
    pairs, _ = await catalog.translate([("q", "streetcar")], proposal)
    assert dict(pairs)["q"] == "railways"


async def test_exploratory_fallback_preserves_filters_and_cites_related_maps(monkeypatch, client):
    search = AsyncMock(side_effect=[([], 0), (["city"], 36)])
    monkeypatch.setattr(catalog, "search_ids", search)
    monkeypatch.setattr(
        catalog, "evidence", AsyncMock(return_value={"city": {"dct_title_s": "View of Chicago"}})
    )
    client.generate.side_effect = [
        plan(
            keywords="art deco inspired birds-eye major cities",
            resource_class="Maps",
            visual_style="Art Deco",
        ),
        Summary(
            visual_answer=None,
            visual_ids=[],
            claims=[Claim(statement="Chicago panorama", record_id="city", field="dct_title_s")],
            suggestions=[],
        ),
    ]
    scope = [("include_filters[schema_provider_s][]", "Library")]
    response = await respond(
        Turn(
            message="I’m looking for art deco inspired birds-eye maps of major cities. Help!",
            search_params="include_filters[year_range][start]=1920",
        ),
        scope,
        client,
    )
    assert response.status == "answered"
    assert dict(response.search_params)["q"] == "bird's eye view"
    assert response.total_count == 36
    assert "Art Deco" in response.search_note
    assert "broadened" in response.search_note
    for call in search.await_args_list:
        assert scope[0] in call.args[0]
        assert ("include_filters[year_range][start]", "1920") in call.args[0]
    assert "Library" not in response.search_url


async def test_alternative_keyword_limits():
    proposal = plan(keywords="rail tourism poster", alternatives=["", "*:*", "rail tourism"])
    assert catalog.related_queries("Show me rail tourism posters", proposal, proposal.keywords) == [
        "rail tourism"
    ]
    assert not catalog.related_queries("Only rail tourism posters", proposal, proposal.keywords)
    assert not catalog.related_queries("Maps", plan(alternatives=["rail"]), "")


async def test_visual_fallback_only_displays_verified_ids_and_sends_no_images(monkeypatch, client):
    from app.services.conversation import visual
    from app.services.conversation.service import VisualMatch

    monkeypatch.setenv("CONVERSATION_VISUAL_ENABLED", "true")
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=([], 0)))
    card = VisualMatch(
        id="a",
        title="London",
        period="1909",
        description="Illustrated view",
        url="/resources/a",
        preview="data:image/jpeg;base64,PRIVATE",
    )
    suggestions = AsyncMock(return_value=[card])
    monkeypatch.setattr(visual, "suggestions", suggestions)
    client.generate.side_effect = [
        plan(visual_query="city drawing", keywords="skyline"),
        Summary(
            visual_answer="Unverified lead",
            visual_ids=["invented", "a", "a"],
            claims=[],
            suggestions=[],
        ),
    ]
    response = await respond(Turn(message="Show me skylines"), [], client)
    assert response.visual_matches == [card]
    assert not response.visual_answer
    assert response.status == "results"
    prompt = client.generate.await_args.args[1]
    assert "PRIVATE" not in str(prompt)
    assert prompt["previews"][0]["description"] == "Illustrated view"


async def test_summary_outage_preserves_verified_previews(monkeypatch, client):
    from app.services.conversation import visual
    from app.services.conversation.service import VisualMatch

    monkeypatch.setenv("CONVERSATION_VISUAL_ENABLED", "true")
    cards = [
        VisualMatch(
            id=str(i),
            title="City map",
            period="",
            description="",
            url=f"/resources/{i}",
            preview="data:image/jpeg;base64,PRIVATE",
        )
        for i in range(4)
    ]
    monkeypatch.setattr(visual, "suggestions", AsyncMock(return_value=cards))
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=([], 0)))
    client.generate.side_effect = [plan(visual_query="city panorama"), TimeoutError()]
    result = await respond(Turn(message="Show me city panoramas"), [], client)
    assert result.visual_matches == cards[:3]
    assert not result.visual_answer
    assert "couldn’t summarize" in result.answer


async def test_visual_disabled_stays_off(monkeypatch, client):
    from app.services.conversation import visual

    monkeypatch.delenv("CONVERSATION_VISUAL_ENABLED", raising=False)
    lookup = AsyncMock()
    monkeypatch.setattr(visual, "suggestions", lookup)
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=([], 0)))
    client.generate.return_value = plan(visual_query="hand colored", keywords="hand colored")
    response = await respond(Turn(message="Show me hand colored maps"), [], client)
    assert response.status == "empty"
    lookup.assert_not_called()


async def test_date_refinement_preserves_visual_intent(monkeypatch, client):
    from app.services.conversation import visual

    monkeypatch.setenv("CONVERSATION_VISUAL_ENABLED", "true")
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=([], 0)))
    lookup = AsyncMock(return_value=[])
    monkeypatch.setattr(visual, "suggestions", lookup)
    client.generate.return_value = plan(keywords="major cities")
    result = await respond(
        Turn(
            message="Only maps from 1920 to 1939, please.",
            search_params="q=bird%27s+eye+view&include_filters[gbl_resourceClass_sm][]=Maps",
            history=[
                {
                    "question": "Show me illustrated city maps",
                    "answer": "Try these.",
                    "visual_query": "illustrated city skyline",
                }
            ],
        ),
        [],
        client,
    )
    assert result.visual_query == "illustrated city skyline"
    assert lookup.await_args.args[0] == result.visual_query
    filters = dict(lookup.await_args.args[1])
    assert filters["q"] == "bird's eye view"
    assert filters[catalog.YEAR + "[start]"] == "1920"
    assert filters[catalog.YEAR + "[end]"] == "1939"


async def test_chat_answers_quoted_follow_up_using_verified_preview(monkeypatch, client):
    from app.services.conversation import visual
    from app.services.conversation.service import VisualMatch

    monkeypatch.setenv("CONVERSATION_VISUAL_ENABLED", "true")
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=([], 0)))
    card = VisualMatch(
        id="city",
        title="Chicago",
        period="1931",
        description="Buildings with ornate lettering",
        url="/resources/city",
        preview="data:image/jpeg;base64,PRIVATE",
    )
    monkeypatch.setattr(visual, "suggestions", AsyncMock(return_value=[card]))
    client.generate.side_effect = [
        plan(visual_query="city maps", keywords="Chicago"),
        Summary(
            visual_ids=["city"],
            visual_answer="I'd start with Chicago for its lettering.",
            claims=[],
            suggestions=[],
        ),
    ]
    result = await respond(
        Turn(
            message='Why did you recommend "Chicago"?',
            mode="ask",
            history=[{"question": "Illustrated maps?", "answer": "Try Chicago."}],
        ),
        [],
        client,
    )
    assert result.visual_answer == "I'd start with Chicago for its lettering."
    assert result.visual_matches == [card]
    context = client.generate.await_args.args[1]
    assert context["recent_conversation"][-1]["answer"] == "Try Chicago."
    assert "PRIVATE" not in str(context)


@pytest.mark.parametrize("available", [True, False])
async def test_follow_up_revisits_displayed_maps_only(monkeypatch, client, available):
    from app.services.conversation import visual
    from app.services.conversation.service import VisualMatch

    monkeypatch.setenv("CONVERSATION_VISUAL_ENABLED", "true")
    card = VisualMatch(
        id="a",
        title="Chicago",
        period="1931",
        description="Decorative border",
        url="/resources/a",
        preview="data:image/jpeg;base64,PRIVATE",
    )
    revisit = AsyncMock(return_value=[card] if available else [])
    monkeypatch.setattr(visual, "revisit", revisit)
    search = AsyncMock()
    monkeypatch.setattr(catalog, "search_ids", search)
    client.generate.side_effect = [
        plan(action="discuss_previews", keywords="major cities"),
        Summary(
            visual_ids=["a"],
            visual_answer="I'd open Chicago for its border.",
            claims=[],
            suggestions=[],
        ),
    ]
    theme = [("include_filters[schema_provider_s][]", "Library")]
    result = await respond(
        Turn(
            message="Which one should I look at first, and why?",
            history=[
                {
                    "question": "Art deco bird's-eye maps?",
                    "answer": "Chicago, London",
                    "visual_query": "illustrated city",
                    "visual_ids": ["a", "b"],
                }
            ],
            search_params="q=city",
        ),
        theme,
        client,
    )
    revisit.assert_awaited_once_with(["a", "b"], [("q", "city"), *theme])
    search.assert_not_called()
    assert result.search_url == "/search?q=city"
    assert result.visual_query == "illustrated city"
    if available:
        assert result.visual_matches == [card]
        assert result.visual_answer == "I'd open Chicago for its border."
        context = client.generate.await_args.args[1]
        assert not context["records"]
        assert "PRIVATE" not in str(context)
    else:
        assert result.status == "empty"
        assert client.generate.await_count == 1


async def test_named_water_body_search_and_citation_thumbnails(monkeypatch, client):
    def match(label, kind):
        return {"attributes": {"display_name": label, "placetype": kind}}

    items = [
        match("Lake Superior, United States", "lake"),
        match("Lake Superior Provincial Park, Ontario", "nature_reserve"),
        match("Lake Superior, Nigeria", "lake"),
    ]
    monkeypatch.setattr(
        catalog, "build_nominatim_search_response", AsyncMock(return_value={"data": items})
    )
    monkeypatch.delenv("CONVERSATION_VISUAL_ENABLED", raising=False)
    records = {"a": {"dct_title_s": "Lake Superior"}, "b": {"dct_title_s": "Highway"}}
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=(list(records), 105)))
    monkeypatch.setattr(catalog, "evidence", AsyncMock(return_value=records))
    monkeypatch.setattr(
        previews, "for_records", lambda ids: {"a": "data:image/jpeg;base64,PRIVATE"}
    )
    proposal = plan(keywords="", place="Lake Superior", resource_class="Maps")
    client.generate.side_effect = [
        proposal,
        Summary(
            visual_answer=None,
            visual_ids=[],
            claims=[
                Claim(record_id=i, field="dct_title_s", statement=records[i]["dct_title_s"])
                for i in ["b", "a"]
            ],
            suggestions=[],
        ),
    ]
    result = await respond(
        Turn(message="I’m looking for Lake Superior maps before 1960"), [], client
    )
    params = dict(result.search_params)
    assert params["q"] == "Lake Superior"
    assert params[catalog.YEAR + "[end]"] == "1959"
    assert params["include_filters[gbl_resourceClass_sm][]"] == "Maps"
    assert "geo_label" not in params
    assert result.citations[0].preview is None
    assert result.citations[1].preview.endswith("PRIVATE")
    assert not result.visual_matches
    context = client.generate.await_args.args[1]
    assert context["thumbnail_ids"] == ["a"]
    assert "PRIVATE" not in str(context)

    # A specific spatial request still needs a real boundary and excludes the park.
    client.generate.side_effect = [proposal.model_copy(update={"relation": "within"})]
    follow = await respond(
        Turn(message="Show maps entirely within Lake Superior", mode="ask"), [], client
    )
    assert follow.total_count is None
    assert follow.status == "clarify"
    assert follow.answer == "Which Lake Superior did you mean?"
    assert follow.suggestions == ["Lake Superior, United States", "Lake Superior, Nigeria"]


async def test_missing_place_has_no_fake_suggestion(monkeypatch, client):
    monkeypatch.setattr(
        catalog, "build_nominatim_search_response", AsyncMock(return_value={"data": []})
    )
    client.generate.return_value = plan(place="Unlocated")
    result = await respond(Turn(message="Show maps of Unlocated", mode="ask"), [], client)
    assert result.status == "clarify"
    assert "Unlocated" in result.answer
    assert result.suggestions == []


@pytest.mark.parametrize("action", ["compare", "discuss_previews"])
async def test_discuss_prior_citations_rechecks_search_scope(monkeypatch, client, action):
    eligible = AsyncMock(return_value=["lake"])
    monkeypatch.setattr(catalog, "eligible_ids", eligible)
    evidence = AsyncMock(return_value={"lake": {"dct_title_s": "Lake Superior"}})
    monkeypatch.setattr(catalog, "evidence", evidence)
    client.generate.side_effect = [
        plan(action=action, keywords="other topic"),
        Summary(
            visual_ids=[],
            visual_answer=None,
            claims=[Claim(record_id="lake", field="dct_title_s", statement="Lake Superior")],
            suggestions=[],
        ),
    ]
    result = await respond(
        Turn(
            mode="ask",
            message="Which of those would you choose?",
            search_params="q=Lake+Superior",
            history=[
                {
                    "question": "Lake maps?",
                    "answer": "See these two.",
                    "citation_ids": ["lake", "hidden"],
                }
            ],
        ),
        [],
        client,
    )
    assert result.search_url == "/search?q=Lake+Superior"
    eligible.assert_awaited_once_with(
        [("q", "Lake Superior")], ["lake", "hidden"], match_keywords=True
    )
    evidence.assert_awaited_once_with(["lake"])
    assert result.total_count is None
    assert [c.id for c in result.citations] == ["lake"]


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


async def test_regional_coverage_does_not_confirm_named_feature(monkeypatch, client):
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(return_value=["lake"]))
    monkeypatch.setattr(
        catalog,
        "evidence",
        AsyncMock(return_value={"lake": {"dct_title_s": "Lake Superior and northern Michigan"}}),
    )
    client.generate.return_value = plan(action="compare", feature_name="Isle Royale")
    result = await respond(
        Turn(
            mode="ask",
            message="Which of those show Isle Royale?",
            search_params="q=Lake+Superior",
            history=[
                {"question": "Lake maps?", "answer": "A regional map.", "citation_ids": ["lake"]}
            ],
        ),
        [],
        client,
    )
    assert not result.citations
    assert "can’t confirm" in result.answer
    assert result.suggestions == ["Find maps of Isle Royale"]
    client.generate.assert_awaited_once()


async def test_iowa_followups_keep_topic_and_separate_related_results(monkeypatch, client):
    state = {"display_name": "Iowa, United States", "placetype": "state"}
    monkeypatch.setattr(
        catalog,
        "build_nominatim_search_response",
        AsyncMock(return_value={"data": [{"attributes": state}]}),
    )
    search = AsyncMock(
        side_effect=[
            ([], 0),
            (["county"], 1),
            ([], 0),
            (["county", "county2"], 2),
            ([], 0),
            ([], 0),
        ]
    )
    monkeypatch.setattr(catalog, "search_ids", search)
    monkeypatch.setattr(
        catalog,
        "evidence",
        AsyncMock(return_value={"county": {"dct_title_s": "Livestock by county"}}),
    )
    answer = Summary(
        visual_answer=None,
        visual_ids=[],
        claims=[
            Claim(statement="County livestock totals", record_id="county", field="dct_title_s")
        ],
        suggestions=[],
    )
    client.generate.side_effect = [
        plan(
            keywords="pork industry",
            place="Iowa",
            resource_class="Maps",
            alternatives=["agriculture"],
        ),
        answer,
        plan(keywords="agriculture", resource_class="Maps", start=1980, remove=["place"]),
        answer,
    ]
    history = []
    params = ""
    turns = []
    for message in [
        "Agricultural maps in the state of Iowa, particularly the pork industry",
        "Let’s find a data or maps from after 1980",
        "So are there no Iowa pork industry maps after 1980?",
        "Where else can I search outside the Geo portal for that information?",
    ]:
        reply = await respond(
            Turn(message=message, mode="ask", history=history, search_params=params), [], client
        )
        turns.append(reply)
        params = reply.search_url.split("?")[1]
        history.append(
            dict(
                question=message,
                answer=reply.answer,
                related_topic=reply.related_topic,
                citation_ids=[x.id for x in reply.citations],
            )
        )
        assert dict(reply.search_params)[catalog.SPATIAL] == "Iowa"
        assert dict(reply.search_params)["q"] == catalog.SWINE_QUERY
    first, second, third, last = turns
    assert first.total_count == 0 and first.related_count == 1
    assert second.total_count == 0 and second.related_count == 2
    assert "livestock" in second.related_url
    assert dict(second.search_params)[catalog.YEAR + "[start]"] == "1981"
    assert dict(second.search_params)["include_filter_operator"] == "or"
    assert [v for k, v in second.search_params if k == catalog.CLASS_KEY] == ["Maps", "Datasets"]
    assert third.status == "empty" and "maps covering Iowa from 1981" in third.answer
    assert last.status == "guidance" and last.total_count is None
    assert last.search_url == third.search_url
    assert len(last.external_sources) == 3
    assert "Iowa" in last.external_sources[0].title
    assert client.generate.await_count == 4
    assert search.await_count == 6


async def test_outside_question_does_not_disclose_query_or_spend_credits(client):
    result = await respond(
        Turn(mode="ask", message="Where else can I search for this?", search_params="q=sensitive"),
        [],
        client,
    )
    assert result.status == "guidance"
    assert result.external_sources
    assert all("sensitive" not in item.url for item in result.external_sources)
    client.generate.assert_not_awaited()


async def test_broader_topics_cannot_drop_intent_or_inject_operators():
    proposal = plan(keywords="wheat", broader_topic="crops", alternatives=["farming"])
    assert not catalog.related_queries("Particularly wheat", proposal, "wheat")
    assert catalog.broader_topic("Find wheat", proposal, "wheat") == "crops"
    assert not catalog.broader_topic("Only wheat", proposal, "wheat")
    assert not catalog.broader_topic("Find wheat", plan(broader_topic="*:*"), "wheat")


async def test_confirmation_does_not_override_a_changed_subject_or_location():
    pairs = [("q", "roads"), (catalog.SPATIAL, "Iowa")]
    assert catalog.confirmation("Are there no rail maps after 1990?", pairs) is None
    assert catalog.confirmation("Are there no roads in Ohio?", pairs) is None
    assert catalog.confirmation("Are there no Iowa roads maps?", pairs).resource_class == "Maps"
