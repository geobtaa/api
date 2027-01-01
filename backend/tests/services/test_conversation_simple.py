"""Synthetic, model-free checks for simple catalog discovery."""

import json
import logging
import secrets
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import httpx
import pytest
from fastapi import FastAPI

from app.api.v1.endpoint_modules import conversation
from app.services.conversation import catalog, investigation, provider, research, service, simple
from tests.services.test_research_planning import blueprint, target

pytestmark = pytest.mark.asyncio


@pytest.fixture
def model():
    p = provider.Provider()
    p.generate = AsyncMock()
    return p


@pytest.fixture
def local(monkeypatch):
    async def allowed(scope, ids):
        return [rid for rid in ids if rid != "outside"]

    async def evidence(ids):
        return {rid: {"dct_title_s": "Survey " + rid} for rid in ids if rid != "private"}

    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(side_effect=allowed))
    monkeypatch.setattr(catalog, "evidence", AsyncMock(side_effect=evidence))
    lookup = AsyncMock(return_value=(["a", "b", "c"], 3))
    monkeypatch.setattr(catalog, "search_ids", lookup)
    return lookup


async def test_success_uses_one_planner_call_and_returns_no_generated_prose(local, model):
    prose = "This text must never reach the patron."
    model.generate.return_value = blueprint(
        needs=[target().model_copy(update={"label": prose, "retries": [prose]})],
        goal=prose,
        advice=prose,
    )
    reply = await service.respond(service.Turn(message="Beaches", mode="ask"), [], model)
    model.generate.assert_awaited_once()
    prompt, context, schema = model.generate.await_args.args
    assert prompt == investigation.PLAN and schema is investigation.Blueprint
    assert "records" not in context
    assert reply.status == "results" and reply.message is None
    assert prose not in reply.model_dump_json()
    assert set(reply.model_dump()) == {
        "status",
        "message",
        "discovery",
        "research",
        "search_url",
        "search_params",
        "usage",
    }
    assert [r.id for r in reply.discovery.records] == ["a", "b", "c"]
    assert reply.discovery.records[0].title == "Survey a"
    assert reply.discovery.records[0].reason == "Date not listed."


async def test_interleaves_at_most_three_needs_and_rechecks_access(local):
    async def search(pairs, limit):
        term = dict(pairs)["q"]
        return ["outside", "private", "shared", *[term + str(i) for i in range(7)]], 10

    local.side_effect = search
    active = [(catalog.CLASS_KEY, "Maps"), ("exclude_filters[dct_language_sm][]", "French")]
    theme = [("include_filters[schema_provider_s][]", "Library")]
    plan = simple.Plan(active, [target(t) for t in ("one", "two", "three", "four")])
    found = await simple.search(plan, theme)
    assert local.await_count == 3
    assert [r.id for r in found.records] == [
        "shared",
        "one0",
        "two0",
        "three0",
        "one1",
        "two1",
        "three1",
        "one2",
        "two2",
        "three2",
    ]
    for call in [*local.await_args_list, *catalog.eligible_ids.await_args_list]:
        assert set(active + theme) <= set(call.args[0])
    assert "outside" not in catalog.evidence.await_args.args[0]


async def test_followup_rechecks_displayed_positions(model, local):
    model.generate.return_value = blueprint(action="compare", references=[2, 3])
    result = await service.respond(
        service.Turn(
            mode="ask",
            message="Compare",
            history=[
                service.Exchange(question="Earlier", recommendation_ids=["b", "outside", "a"])
            ],
        ),
        [],
        model,
    )
    catalog.evidence.assert_awaited_once_with(["a"])
    model.generate.assert_awaited_once()
    assert [r.id for r in result.discovery.records] == ["a"]
    local.assert_not_awaited()


async def test_uncertain_geography_and_dates_never_remove_or_demote_records(local, monkeypatch):
    plan = simple.Plan(
        [],
        [target(first=1990, last=1995)],
        [research.Area(name="Town", parent="Ohio", kind="settlement")],
        "observation",
    )
    monkeypatch.setattr(
        catalog,
        "evidence",
        AsyncMock(
            return_value={
                "a": {
                    "dct_title_s": "Regional",
                    "dct_spatial_sm": "Ohio",
                    "dct_temporal_sm": "1980",
                },
                "b": {"dct_title_s": "Other"},
                "c": {"dct_title_s": "Town, Ohio", "dct_temporal_sm": "1992"},
            }
        ),
    )
    discovery = await simple.search(plan, [])
    assert [r.id for r in discovery.records] == ["a", "b", "c"]
    assert "Regional" in discovery.records[0].reason and "outside" in discovery.records[0].reason
    assert "not confirmed" in discovery.records[1].reason
    assert "overlaps" in discovery.records[2].reason
    assert not any(k.startswith(catalog.YEAR) for k, v in local.await_args.args[0])


async def test_success_streams_records_once_and_reserves_only_for_planning(
    local, monkeypatch, caplog
):
    # Mock only transport and ledger. Use the actual planner schema, provider and SSE endpoint.
    token = secrets.token_hex()
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", token)
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setattr(conversation, "limit", AsyncMock())
    caplog.set_level(logging.INFO, logger=conversation.__name__)
    monkeypatch.setattr(provider, "reserve", AsyncMock(return_value=1))
    monkeypatch.setattr(provider, "reconcile", AsyncMock())
    transport = AsyncMock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "http://test"),
            json={
                "status": "completed",
                "usage": {"input_tokens": 80, "output_tokens": 10},
                "output": [
                    {"content": [{"type": "output_text", "text": blueprint().model_dump_json()}]}
                ],
            },
        )
    )
    app = FastAPI()
    app.include_router(conversation.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        submit = client.post
        monkeypatch.setattr(httpx.AsyncClient, "post", transport)
        result = await submit(
            "/search/conversation",
            json={"message": "Beaches", "mode": "ask"},
            headers={"accept": "text/event-stream", "x-conversation-token": token},
        )
    frames = [
        (f.splitlines()[0], json.loads(f.splitlines()[1].removeprefix("data: ")))
        for f in result.text.strip().split("\n\n")
    ]
    assert [name for name, _ in frames] == ["event: progress", "event: records"]
    data = frames[1][1]
    assert data["status"] == "results" and data["message"] is None
    assert [r["id"] for r in data["discovery"]["records"]] == ["a", "b", "c"]
    assert "Measure coastal change" not in result.text
    transport.assert_awaited_once()
    payload = transport.await_args.kwargs["json"]
    assert payload["instructions"] == investigation.PLAN
    cost = (
        provider.input_bound(payload) * provider.INPUT
        + payload["max_output_tokens"] * provider.OUTPUT
    )
    provider.reserve.assert_awaited_once_with(cost)
    provider.reconcile.assert_awaited_once_with(1, cost, 80 * provider.INPUT + 10 * provider.OUTPUT)
    logs = [r.getMessage() for r in caplog.records if r.name == conversation.__name__]
    assert len(logs) == 1 and "outcome=results" in logs[0] and "calls=1" in logs[0]
    assert "budget_stop=false" in logs[0]


async def test_patron_filters_and_polygon_apply_to_every_term(local, model):
    points = [(45, -104), (45, -109), (41, -109), (41, -104)]
    active = [
        (catalog.CLASS_KEY, "Maps"),
        (catalog.CLASS_KEY, "Web services"),
        ("include_filter_operator", "or"),
        ("exclude_filters[dct_language_sm][]", "French"),
        (catalog.YEAR + "[start]", "1970"),
        (catalog.YEAR + "[end]", "2005"),
        (catalog.GEO + "[type]", "polygon"),
        (catalog.GEO + "[field]", "locn_geometry"),
        (catalog.GEO + "[relation]", "intersects"),
        *[
            (f"{catalog.GEO}[points][{i}][{k}]", str(v))
            for i, pt in enumerate(points)
            for k, v in zip(("lat", "lon"), pt, strict=True)
        ],
    ]
    theme = [("include_filters[schema_provider_s][]", "Library")]
    area = research.Area(name="Town", parent="Ohio", kind="settlement")
    model.generate.side_effect = [
        blueprint(
            needs=[target("roads", 1920, 1930), target("parks")],
            areas=[area, area.model_copy(update={"name": "West"})],
            place="Town",
            time_role="publication",
            resource_class="Datasets",
            file_format="PDF",
            preferred=["class", "format"],
            remove=["years", "place"],
            relation="within",
        ),
    ]
    local.side_effect = [(["a", "b", "c"], 3), (["c", "d", "a"], 3)]
    turn = service.Turn(
        message="Find roads and parks", mode="ask", search_params=urlencode([("q", "old"), *active])
    )
    result = await service.respond(turn, theme, model)
    model.generate.assert_awaited_once()
    assert [r.id for r in result.discovery.records] == ["a", "c", "b", "d"]
    assert result.search_params == active + [("q", "roads Town")]
    assert local.await_count == 2
    for call, term in zip(local.await_args_list, ["roads Town", "parks Town"], strict=True):
        assert call.args == (active + [("q", term)] + theme,)
        assert call.kwargs == {"limit": 10}
        geo = catalog.arguments(call.args[0])["include_filters"]["geo"]
        assert geo["relation"] == "intersects"
        assert [(pt["lat"], pt["lon"]) for pt in geo["points"]] == points
    catalog.eligible_ids.assert_awaited_once_with(active + theme, ["a", "c", "b", "d"])
    context = model.generate.await_args_list[0].args[1]
    assert context["map_filter"] and "-109" not in json.dumps(context)


async def test_empty_search_has_no_retries(local, model):
    local.return_value = ([], 0)
    model.generate.return_value = blueprint(
        action="clarify",
        clarification="location",
        needs=[target("Town roads").model_copy(update={"retries": ["paths"]})],
        areas=[research.Area(name="Town", parent="Ohio", kind="settlement")],
    )
    reply = await service.respond(service.Turn(message="Find roads", mode="ask"), [], model)
    local.assert_awaited_once_with([("q", "Town roads Town")], limit=10)
    assert reply.status == "empty" and not reply.discovery.records
    assert reply.message == "No public records found."
    assert reply.discovery.attempts[0].hits == 0
    catalog.evidence.assert_not_awaited()
    model.generate.assert_awaited_once()


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize(
    "failure,expected,status",
    [
        (TimeoutError("private failure"), "Search failed. Try again or use keyword search.", 503),
        (
            provider.BudgetExceeded("private failure"),
            "Pilot budget reached. Use keyword search.",
            429,
        ),
    ],
)
async def test_failed_planner_offers_keyword_search(
    local, model, monkeypatch, stream, failure, expected, status
):
    token = secrets.token_hex()
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_PILOT_TOKEN", token)
    monkeypatch.setattr(conversation, "limit", AsyncMock())
    monkeypatch.setattr(conversation, "Provider", lambda: model)
    model.generate.side_effect = failure
    app = FastAPI()
    app.include_router(conversation.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await client.post(
            "/search/conversation",
            json={"message": "Find roads", "mode": "ask"},
            headers={
                "accept": "text/event-stream" if stream else "application/json",
                "x-conversation-token": token,
            },
        )
    if stream:
        assert "event: error" in result.text and "event: records" not in result.text
    else:
        assert result.status_code == status
    assert expected in result.text and "private failure" not in result.text
    model.generate.assert_awaited_once()
    local.assert_not_awaited()


async def test_followup_retains_topic_and_place(local, model):
    area = research.Area(name="Town", parent="Ohio", kind="settlement")
    model.generate.side_effect = [
        blueprint(areas=[area]),
        blueprint(intent="adjust", subject_changed=False, needs=[]),
    ]
    first = await service.respond(service.Turn(message="Find beaches", mode="ask"), [], model)
    turn = service.Turn(
        message="Try again",
        mode="ask",
        research=first.research,
        history=[service.Exchange(question="Find beaches")],
        search_params=urlencode(first.search_params),
    )
    await service.respond(turn, [], model)
    local.assert_awaited_with([("q", "beaches Town")], limit=10)


NOTICE = "To limit results by date, type, format or access, use Edit filters."


def followup(first, message):
    return service.Turn(
        mode="ask",
        message=message,
        research=first.research,
        history=[service.Exchange(question="Find beaches")],
        search_params=urlencode(first.search_params),
    )


@pytest.mark.parametrize(
    ("field", "value", "preference", "key"),
    [
        ("resource_class", "Maps", "class", catalog.CLASS_KEY),
        ("file_format", "GeoTIFF", "format", "include_filters[dct_format_s][]"),
        ("access", "Public", "access", "include_filters[dct_accessRights_s][]"),
    ],
)
@pytest.mark.parametrize("scope", ["requested", "preferred", "mentioned", "active"])
async def test_followup_limits_are_never_applied_by_the_planner(
    model, local, field, value, preference, key, scope
):
    active = [(key, value)] if scope == "active" else []
    model.generate.side_effect = [
        blueprint(),
        blueprint(
            action="refine",
            intent="adjust",
            subject_changed=False,
            needs=[],
            preferred=[preference] if scope == "preferred" else [],
            **{field: value},
        ),
    ]
    first = await service.respond(
        service.Turn(mode="ask", message="Find beaches", search_params=urlencode(active)), [], model
    )
    message = f"Any {value} available?" if scope == "mentioned" else f"Only {value}"
    result = await service.respond(followup(first, message), [], model)
    assert result.message == (NOTICE if scope in {"requested", "preferred"} else None)
    assert result.status == "results" and result.discovery.records == first.discovery.records
    assert result.search_params == active + [("q", "beaches")]
    local.assert_awaited_with(result.search_params, limit=10)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Only datasets", NOTICE),
        ("Limit results to data sets", NOTICE),
        ("Just GeoTIFF", NOTICE),
        ("The records must be public", NOTICE),
        ("GeoTIFF format only", NOTICE),
        ("Any datasets on public land?", None),
        ("I prefer GeoTIFF if possible", None),
        ("Only records from this library, including datasets", None),
        ("Not only datasets", None),
        ("Just maps", None),
        ("Find beaches", None),
    ],
)
async def test_notice_requires_the_patron_to_limit_the_proposed_value(
    model, local, message, expected
):
    model.generate.return_value = blueprint(
        resource_class="Datasets", file_format="GeoTIFF", access="Public"
    )
    result = await service.respond(service.Turn(mode="ask", message=message), [], model)
    assert result.message == expected
    assert [r.id for r in result.discovery.records] == ["a", "b", "c"]
    assert result.search_params == [("q", "beaches")]


async def test_followup_updates_dates_and_role_for_retained_subjects(model, local):
    model.generate.side_effect = [
        blueprint(time_role="publication", needs=[target("beaches", 1970, 1979), target("dunes")]),
        blueprint(
            action="refine",
            intent="adjust",
            subject_changed=False,
            time_role="observation",
            needs=[target("replacement", 1990, 1995)],
        ),
    ]
    local.side_effect = [(["a"], 1), (["b"], 1)] * 2
    catalog.evidence.side_effect = None
    catalog.evidence.return_value = {
        "a": {"dct_title_s": "A", "dct_issued_s": "1971", "dct_temporal_sm": "1988"},
        "b": {"dct_title_s": "B", "dct_issued_s": "2001", "dct_temporal_sm": "1992"},
    }
    first = await service.respond(service.Turn(mode="ask", message="Find beaches"), [], model)
    result = await service.respond(
        followup(first, "Only observations from 1990 to 1995"), [], model
    )
    assert result.message == NOTICE
    assert result.research.time_role == "observation"
    assert [(n.term, n.first, n.last) for n in result.research.needs] == [
        ("beaches", 1990, 1995),
        ("dunes", 1990, 1995),
    ]
    assert [r.reason for r in result.discovery.records] == [
        "Listed date is outside the requested period.",
        "Date overlaps the requested period.",
    ]
    assert [c.args[0] for c in local.await_args_list[-2:]] == [[("q", "beaches")], [("q", "dunes")]]


@pytest.mark.parametrize(
    ("message", "first", "last"),
    [
        ("Only observations before 1940", None, 1939),
        ("Only observations in the 1990s", 1990, 1999),
    ],
)
async def test_followup_period_can_have_different_inclusive_bounds(
    model, local, message, first, last
):
    model.generate.side_effect = [
        blueprint(),
        blueprint(
            intent="adjust",
            subject_changed=False,
            time_role="observation",
            needs=[target(first=first, last=last)],
        ),
    ]
    initial = await service.respond(service.Turn(mode="ask", message="Find beaches"), [], model)
    result = await service.respond(followup(initial, message), [], model)
    assert result.message == NOTICE
    assert result.research.needs == [research.SearchTerm(term="beaches", first=first, last=last)]
    assert not result.discovery.attempts[0].filters


@pytest.mark.parametrize("active_end", [None, "1995", "2000"])
async def test_followup_publication_limit_without_new_terms(model, local, active_end):
    active = [(catalog.YEAR + "[end]", active_end)] if active_end else []
    model.generate.side_effect = [
        blueprint(),
        blueprint(intent="adjust", subject_changed=False, needs=[], end=1995),
    ]
    first = await service.respond(
        service.Turn(mode="ask", message="Find beaches", search_params=urlencode(active)), [], model
    )
    result = await service.respond(followup(first, "Published through 1995"), [], model)
    assert result.message == (None if active_end == "1995" else NOTICE)
    assert result.research.time_role == "publication"
    assert result.research.needs[0].last == 1995
    assert result.discovery.records[0].reason == "Requested period not confirmed."
    assert result.discovery.attempts[0].filters == active


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Washington, DC", "Washington DC"),
        ("Lewis AND Clark", "Lewis Clark"),
        ("Valley: OR (Lake) NOT", "Valley Lake"),
        ("x" * 76 + " ANDerson", "x" * 76),
        ("AND OR NOT", ""),
    ],
)
async def test_area_cleanup_preserves_search_and_valid_followup_state(model, local, name, expected):
    model.generate.return_value = blueprint(
        areas=[research.Area(name=name, parent="North, AND South", kind="region")],
    )
    result = await service.respond(service.Turn(mode="ask", message="Find beaches"), [], model)
    assert result.status == "results"
    local.assert_awaited_once_with([("q", ("beaches " + expected).strip())], limit=10)
    assert [(a.name, a.parent) for a in result.research.areas] == (
        [(expected, "North South")] if expected else []
    )


async def test_inferred_observation_period_is_labeled_only(local, model):
    model.generate.side_effect = [
        blueprint(time_role="observation", needs=[target("farms", 1930, 1939)]),
    ]
    reply = await service.respond(
        service.Turn(mode="ask", message="What did farms look like during the Dust Bowl?"),
        [],
        model,
    )
    assert not reply.discovery.attempts[0].filters
    assert reply.message is None
    assert "inferred period" in reply.discovery.records[0].reason.lower()


@pytest.mark.parametrize("action", ["compare", "discuss_previews"])
async def test_earlier_reference_reloads_only_authorized_records(local, model, action):
    model.generate.side_effect = [
        blueprint(action=action, reference_turn=2, references=[2, 2, 1]),
    ]
    turn = service.Turn(
        mode="ask",
        message="Compare those records",
        search_params="q=shore&include_filters[year_range][start]=1990",
        history=[
            service.Exchange(question="A?", recommendation_ids=["outside", "a"]),
            service.Exchange(question="B?", recommendation_ids=["b"]),
        ],
    )
    result = await service.respond(turn, [], model)
    assert result.search_params == catalog.parse_context(turn.search_params)
    catalog.eligible_ids.assert_awaited_once_with(
        [(catalog.YEAR + "[start]", "1990")], ["a", "outside"]
    )
    catalog.evidence.assert_awaited_once_with(["a"])
    assert [c.id for c in result.discovery.records] == ["a"]
    local.assert_not_awaited()


@pytest.mark.parametrize("offset,position", [(0, 1), (3, 1), (1, 2)])
async def test_invalid_reference_never_searches_another_exchange(local, model, offset, position):
    model.generate.return_value = blueprint(
        action="compare", reference_turn=offset, references=[position]
    )
    turn = service.Turn(
        mode="ask",
        message="Compare those records",
        history=[
            service.Exchange(question="A?", recommendation_ids=["a", "b"]),
            service.Exchange(question="B?", recommendation_ids=["c"]),
        ],
    )
    result = await service.respond(turn, [], model)
    assert result.status == "clarify"
    catalog.evidence.assert_not_awaited()
    local.assert_not_awaited()
