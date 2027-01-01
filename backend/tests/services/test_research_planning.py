"""Project planning checks use synthetic sources independent of the evaluation prompts."""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.services.conversation import (
    assessment,
    catalog,
    external,
    geography,
    provider,
    research,
    service,
)


def target(term="beaches", first=None, last=None):
    return research.Target(term=term, label=term, retries=[], first=first, last=last)


def plan(**updates):
    fields = dict(
        action="discover",
        keywords=None,
        alternatives=[],
        broader_topic=None,
        feature_name=None,
        visual_style=None,
        visual_query=None,
        place=None,
        relation=None,
        start=None,
        end=None,
        resource_class=None,
        access=None,
        file_format=None,
        remove=[],
        clarification=None,
        subject_changed=False,
        references=[],
        reference_turn=1,
        needs=[],
        method="",
        goal="Measure coastal change",
        intent="inspect",
        area_type="unsure",
        implied_region=None,
        advice="",
    )
    return research.Strategy(**(fields | updates))


def test_parent_hint_can_only_resolve_one_returned_candidate():
    places = [
        {"display_name": "Arcadia, Florida, United States", "placetype": "town"},
        {"display_name": "Arcadia, California, United States", "placetype": "city"},
    ]
    expected = plan(implied_region="Florida")
    assert catalog.contextual_place(places, expected, []) == places[:1]
    assert catalog.contextual_place(places, plan(implied_region="Other"), []) == places
    assert catalog.contextual_place(places, plan(implied_region="United States"), []) == places
    assert catalog.contextual_place(places, expected, [(catalog.SPATIAL, "California")]) == places
    assert (
        catalog.contextual_place(places, plan(implied_region="Florida", relation="within"), [])
        == places
    )


def test_administrative_level_context_requires_unique_candidate():
    state = {"display_name": "Georgia, United States", "placetype": "state"}
    places = [state, {"display_name": "Georgia", "placetype": "country"}]
    assert catalog.contextual_place(places, plan(area_type="state"), []) == [state]
    assert catalog.contextual_place(places, plan(), []) == places


def test_year_slices_intersect_user_filters_without_widening():
    start = catalog.YEAR + "[start]"
    end = catalog.YEAR + "[end]"
    pairs = [("q", "beaches"), (start, "1970"), (end, "1990"), (catalog.CLASS_KEY, "Maps")]
    assert dict(research.target_scope(pairs, target(first=1960, last=1985))) == dict(pairs) | {
        end: "1985"
    }
    assert dict(research.target_scope(pairs, target(first=1988, last=2010))) == dict(pairs) | {
        start: "1988"
    }
    assert research.target_scope(pairs, target(last=1950)) is None
    assert dict(pairs)[end] == "1990"


def test_manual_date_edits_supersede_stale_targets():
    current = research.state(
        [("q", "beaches"), (catalog.YEAR + "[start]", "1970")],
        needs=[target(first=1970, last=1980), target(first=1990, last=2000)],
    )
    next_plan = research.remember(plan(intent="adjust"), current, [("q", "beaches")])
    assert len(next_plan.needs) == 2 and all(n.first is n.last is None for n in next_plan.needs)
    assert not research.remember(plan(intent="adjust"), current, [("q", "forests")]).needs


def test_forged_state_cannot_supply_boolean_or_excessive_retries():
    for bad in (target("caves OR beaches"), target().model_copy(update={"retries": ["word"] * 8})):
        with pytest.raises(ValidationError):
            research.State(needs=[bad])


@pytest.mark.asyncio
async def test_clarification_is_retained_and_no_unscoped_search_runs(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    choices = ["Springfield, Massachusetts", "Springfield, Illinois"]
    monkeypatch.setattr(catalog, "translate", AsyncMock(return_value=([], choices)))
    called = AsyncMock()
    monkeypatch.setattr(research, "orchestrate", called)
    model = provider.Provider()
    model.generate = AsyncMock(
        side_effect=[
            plan(
                intent="search",
                place="Springfield",
                needs=[target("bridges")],
                goal="Locate bridges",
            ),
            plan(intent="inspect", action="compare"),
        ]
    )
    first = await service.respond(
        service.Turn(message="Locate bridges in Springfield", mode="ask"), [], model
    )
    follow = service.Turn(
        message="Which is the oldest?",
        mode="ask",
        history=[service.Exchange(question="Locate bridges in Springfield", answer=first.answer)],
        research=first.research,
    )
    second = await service.respond(follow, [], model)
    assert second.status == "clarify"
    assert second.suggestions == choices
    assert second.research.goal == "Locate bridges"
    assert second.research.needs[0].term == "bridges"
    called.assert_not_awaited()


@pytest.mark.asyncio
async def test_unscoped_discovery_is_blocked(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    model = provider.Provider()
    model.generate = AsyncMock(return_value=plan())
    lookup = AsyncMock()
    monkeypatch.setattr(catalog, "search_ids", lookup)
    turn = service.Turn(message="What about the other one?", mode="ask")
    assert (await service.respond(turn, [], model)).status == "clarify"
    lookup.assert_not_awaited()


def finding(number=1, record=1, quote="Estuary", field="dct_title_s"):
    return assessment.Finding(
        target=number, record=record, field=field, quote=quote, fit="supported"
    )


@pytest.mark.asyncio
async def test_independent_review_rejects_cross_target_and_unquoted_evidence():
    rows = {
        "a": {"dct_title_s": "Estuary contours"},
        "b": {"dct_title_s": "Other", "ocr · crop": "Estuary"},
    }
    parts = [["a"], ["b"]]
    result = research.Results(
        ["a", "b"], 2, rows, 2, None, {}, [], [], "", ["a", "b"], [], candidates=parts
    )
    model = provider.Provider()
    model.generate = AsyncMock(
        return_value=assessment.Review(
            findings=[
                finding(),
                finding(number=2),
                finding(number=2, record=2, quote="Invented"),
                finding(number=2, record=2, field="ocr · crop"),
                finding(number=7),
                finding(record=0),
            ]
        )
    )
    steps = [research.Step(topic=t, tried=[t], count=1) for t in ("contours", "soundings")]
    await assessment.assess(model, "Find contours and soundings", research.State(), steps, result)
    assert [s.fit for s in steps] == ["supported", "missing"]
    assert result.direct == ["a"] and list(result.records) == ["a"]
    assert result.components == [["a"], []] and result.quotes["a"] == ("dct_title_s", "Estuary")


def test_regional_source_cannot_be_promoted_to_local():
    rows = geography.verify(
        {"a": {"dct_title_s": "Estuary", "dct_spatial_sm": "Oregon"}},
        [("geo_label", "Astoria, Oregon, United States")],
    )
    review = assessment.Review(findings=[finding()])
    assert assessment.accepted(review, rows, [["a"]])[0]["a"][0] == "partial"


@pytest.mark.asyncio
async def test_unavailable_review_fails_closed_without_losing_search():
    result = research.Results(
        ["a"], 1, {"a": {"dct_title_s": "Estuary"}}, 1, 1, {}, [], [], "", ["a"], []
    )
    model = provider.Provider()
    model.generate = AsyncMock(side_effect=TimeoutError)
    steps = [research.Step(topic="coast", tried=["coast"], count=1)]
    await assessment.assess(model, "Find coastlines", research.State(), steps, result)
    assert not result.records and not result.direct and result.ids == ["a"]
    assert steps[0].fit == "unchecked" and "source review" in result.warnings


@pytest.mark.asyncio
async def test_outside_lookups_remain_separate_and_optional(monkeypatch):
    monkeypatch.setenv("CONVERSATION_EXTERNAL_ENABLED", "true")
    lookup = AsyncMock(return_value=[])
    monkeypatch.setattr(external, "lookup", lookup)
    steps = [
        research.Step(topic=t, tried=[t], count=0, fit="missing") for t in ("roads", "forests")
    ]
    response = service.Reply(
        status="empty",
        answer="Missing",
        steps=steps,
        search_params=[("q", "roads OR forests")],
        search_url="/search",
        usage=provider.Usage(),
    )
    turn = service.Turn(message="How about elsewhere?", mode="ask")
    await external.supplement(response, turn, None)
    lookup.assert_not_called()
    await external.supplement(response, turn.model_copy(update={"allow_external": True}), None)
    assert [dict(c.args[0])["q"] for c in lookup.await_args_list] == ["roads", "forests"]
