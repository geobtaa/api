"""Project planning checks use synthetic sources independent of the evaluation prompts."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.services.conversation import (
    assessment,
    catalog,
    external,
    geography,
    guidance,
    inspection,
    investigation,
    provider,
    research,
    selection,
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


def contribution(requested, material=None):
    return assessment.Contribution(
        requirement=requested,
        material=material or requested,
        use=f"Compare the {material or requested} across areas.",
    )


def decision(target=1, passage=1, fit="supported", reason="none", terminology=None, part=None):
    return assessment.Decision(
        target=target,
        passage=passage,
        fit=fit,
        reason=reason,
        terminology=terminology,
        contribution=part,
    )


def verdict(*decisions):
    return assessment.RecordReview(decisions=list(decisions))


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

    async def check(prompt, context, schema, *, record_review):
        assert schema is assessment.RecordReview
        assert record_review or assessment.RECHECK in prompt
        (target,) = context["targets"]
        title = "Estuary contours" if target["target"] == 1 else "Other"
        assert context["record"]["passages"] == [(1, "dct_title_s", title)]
        if target["target"] == 1:
            return verdict(decision(), decision(2), decision(7))
        return verdict(decision(2, 77))

    model.generate = check
    steps = [research.Step(topic=t, tried=[t], count=1) for t in ("contours", "soundings")]
    await assessment.assess(model, "Find contours and soundings", research.State(), steps, result)
    assert [s.fit for s in steps] == ["supported", "unchecked"]
    assert steps[1].assessments[0].reason == "invalid_passage"
    assert result.direct == ["a"] and list(result.records) == ["a"]
    assert result.components == [["a"], []] and result.quotes["a"] == (
        "dct_title_s",
        "Estuary contours",
    )


@pytest.mark.asyncio
async def test_regional_source_cannot_be_promoted_to_local():
    rows = geography.verify(
        {"a": {"dct_title_s": "Estuary", "dct_spatial_sm": "Oregon"}},
        [("geo_label", "Astoria, Oregon, United States")],
    )
    step = research.Step(topic="Estuary", tried=[], count=0)
    check = await assessment.validate(
        "a", rows["a"], step, [decision(part=contribution("Estuary"))], assessment.packet(rows["a"])
    )
    assert (check.fit, check.reason) == ("partial", "place")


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


def blueprint(**updates):
    data = plan(intent="search", needs=[target()], subject_changed=True).model_dump()
    return investigation.Blueprint(
        **(data | dict(areas=[], time_role="unspecified", preferred=[]) | updates)
    )


@pytest.mark.parametrize("role", ["attribute", "event", "observation"])
def test_only_publication_dates_change_catalog_year_filters(role):
    p = blueprint(time_role=role, start=1974, needs=[target(first=1974)])
    resolved = investigation.prepare(p, None, [], "Measurements after 1973")
    assert resolved.start is None
    assert resolved.needs[0].first == (1974 if role == "observation" else None)


def test_two_publication_windows_preserve_gap():
    p = blueprint(
        time_role="publication",
        needs=[target(first=1901, last=1910), target(first=1950, last=1970)],
    )
    resolved = investigation.prepare(p, None, [], "Compare historical editions")
    assert (resolved.start, resolved.end) == (1901, 1970)
    assert resolved.needs[0].last == 1910 and resolved.needs[1].first == 1950


@pytest.mark.asyncio
async def test_independent_state_searches_do_not_geocode_a_union(monkeypatch):
    areas = [
        research.Area(name=name, parent="United States", kind="state")
        for name in ("Florida", "Alabama")
    ]
    p = blueprint(areas=areas, place="Florida and Alabama", keywords="beaches")
    resolve = AsyncMock(side_effect=AssertionError)
    monkeypatch.setattr(catalog, "build_nominatim_search_response", resolve)
    pairs, choices = await investigation.translate([], p)
    assert not choices and catalog.SPATIAL not in dict(pairs)
    assert [
        dict(investigation.area_scope(pairs, a))[catalog.SPATIAL]
        for _, a in investigation.task_list(p, "beaches")
    ] == ["Florida", "Alabama"]
    resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_parent_does_not_create_a_geocoder_filter(monkeypatch):
    a = research.Area(name="Arcadia", parent="Florida", kind="settlement")
    p = blueprint(areas=[a], place=a.name, keywords="beaches")
    lookup = AsyncMock(
        return_value={
            "data": [{"attributes": {"display_name": "Arcadia, California, United States"}}]
        }
    )
    monkeypatch.setattr(catalog, "build_nominatim_search_response", lookup)
    pairs, choices = await investigation.translate([], p)
    assert not choices and "geo_label" not in dict(pairs)
    assert dict(investigation.area_scope(pairs, a))[catalog.SPATIAL] == "Florida"


def test_named_feature_requires_evidence_beyond_region():
    area = research.Area(name="Pebble Bay", parent="California", kind="feature")
    rows = {"a": {"dct_title_s": "Pebble Bay chart"}, "b": {"dct_title_s": "Bay chart, California"}}
    assert list(geography.validate_area(rows, area)) == ["a"]


def test_area_context_does_not_survive_explicit_manual_change():
    a = research.Area(name="Pebble Bay", parent="California", kind="feature")
    prior = research.state([("q", "shoreline"), (catalog.SPATIAL, "California")], areas=[a])
    p = blueprint(intent="adjust", subject_changed=False, needs=[])
    resolved = investigation.prepare(
        p, prior, [("q", "shoreline"), (catalog.SPATIAL, "Oregon")], "Try again"
    )
    assert not resolved.areas


@pytest.mark.asyncio
async def test_search_feedback_and_filter_provenance(monkeypatch):
    requests = []

    async def retrieve(pairs, *args, **kwargs):
        requests.append(dict(pairs))
        rows = {"a": {"dct_title_s": "Tidal series"}} if len(requests) == 2 else {}
        return research.Results(
            list(rows), len(rows), rows, len(rows), len(rows), {}, [], [], "", [], []
        )

    monkeypatch.setattr(research, "retrieve", retrieve)

    async def choose(prompt, context, schema):
        assert schema is investigation.Decisions
        assert context["observations"][0]["samples"] == [[], [{"dct_title_s": "Tidal series"}]]
        return schema(
            calls=[
                dict(tool="series", target=1, term="tidal series"),
                dict(tool="subject", target=1, term="ignored"),
            ]
        )

    model = provider.Provider()
    model.generate = choose
    p = blueprint(
        time_role="observation",
        needs=[target(first=1971, last=1980)],
        preferred=["class"],
        resource_class="Maps",
    )
    start = catalog.YEAR + "[start]"
    fixed = [("q", "beaches"), (start, "1960"), (catalog.SPATIAL, "Oregon")]
    theme = [("include_filters[dct_accessRights_s][]", "Public")]
    result, visible, steps = await investigation.investigate(fixed, theme, p, "", model, "", None)
    assert len(requests) == 3 and requests[-1]["q"] == "tidal series"
    assert [r.get(catalog.CLASS_KEY) for r in requests] == ["Maps", None, None]
    assert [r[start] for r in requests] == ["1971", "1960", "1960"]
    assert all(r[catalog.SPATIAL] == "Oregon" and r[theme[0][0]] == "Public" for r in requests)
    assert visible == fixed and result.ids == ["a"]
    assert [r.operation for r in steps[0].probes] == ["initial", "coverage", "series"]


@pytest.mark.asyncio
async def test_bounded_stop_preserves_manual_filters(monkeypatch):
    empty = research.Results([], 0, {}, 0, 0, {}, [], [], "", [], [])
    retrieve = AsyncMock(return_value=empty)
    monkeypatch.setattr(research, "retrieve", retrieve)
    model = provider.Provider()
    model.generate = AsyncMock(
        return_value=investigation.Decisions(calls=[dict(tool="stop", target=1, term="")])
    )
    pairs = [("q", "beaches"), (catalog.CLASS_KEY, "Datasets")]
    p = blueprint(preferred=["class"], resource_class="Maps")
    _, visible, _ = await investigation.investigate(pairs, [], p, "", model, "", None)
    retrieve.assert_awaited_once()
    assert sorted(retrieve.await_args.args[0]) == sorted(pairs) == sorted(visible)


def test_project_comparison_uses_both_prompts_but_only_initial_grade():
    from scripts.evaluate_research import summarize_projects

    a = dict(
        question="Where?",
        status="empty",
        usage={"cost_nanodollars": 123},
        steps=[],
        events={"final": 2},
    )
    b = dict(a, question="And when?", status="results", answer="Which source?")
    case = dict(
        question="Where?",
        follow_up="And when?",
        grade="Miss",
        assessment="No evidence",
        follow_up_assessment="Recovered",
        turns=[a, b],
    )
    stats = summarize_projects([case], [dict(case, grade="Strong")])
    assert stats["follow_up_questions"] == 1
    assert stats["paired"] == {"declined": 1} and stats["usable"] == 0 and stats["usd"] == 246 / 1e9
    with pytest.raises(ValueError, match="mismatch"):
        summarize_projects([case], [dict(case, follow_up="Why?")])


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Beaches in my area", None),
        ("Maps entirely within the county", "within"),
        ("Maps overlapping the city boundary", "intersects"),
    ],
)
def test_relation_is_grounded_in_explicit_text(message, expected):
    p = blueprint(place="Arcadia", relation="within")
    assert investigation.prepare(p, None, [], message).relation == expected


def test_static_guide_urls_have_no_whitespace():
    import ast
    import inspect

    from app.services.conversation import guidance

    # Parsing joins adjacent literals, including URLs wrapped across lines.
    constants = ast.walk(ast.parse(inspect.getsource(guidance)))
    urls = [
        n.value
        for n in constants
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and n.value.startswith("https://")
    ]
    assert urls and all(not any(c.isspace() for c in url) for url in urls)


def route(action="inspect", turn=1, positions=(), method=""):
    return inspection.Continuation(
        action=action, turn=turn, positions=list(positions), focus="frequency", method=method
    )


def test_references_are_relative_to_a_single_exchange():
    first = service.Exchange(question="A?", answer="A", citation_ids=["a", "b"])
    second = service.Exchange(question="B?", answer="B", citation_ids=["c"])
    history = [first, second]
    assert inspection.resolve(history, route(turn=2, positions=[2, 2, 1])) == (first, ["b", "a"])
    assert inspection.resolve(history, route(turn=0)) == (None, [])
    assert inspection.resolve(history, route(turn=3)) == (None, [])
    assert inspection.resolve(history, route(positions=[2])) == (second, [])


@pytest.mark.asyncio
async def test_read_beyond_catalog_snippet_and_select_dictionary_definition(monkeypatch):
    body = "Observation protocol. " * 260 + "Frequency of acquisition is weekly."

    async def details(ids):
        return {"a": {"dct_description_sm": [body], "dct_creator_sm": ["Earth Lab"]}}, {
            "a": [
                (8, "interval", "Frequency of measurement in days."),
                (9, "rating", "Quality of measurement."),
            ]
        }

    records = {"a": {"dct_title_s": "Acquisitions"}, "retired": {"dct_title_s": "Removed"}}
    monkeypatch.setattr(inspection, "details", details)
    assert await inspection.expand(records, "What was the frequency?", selected=True)
    assert list(records) == ["a"]
    row = records["a"]
    assert "weekly" in row["description · passage"] and row["description · passage"] in body
    assert row["dct_creator_sm"] == "Earth Lab"
    assert row["field · interval (8)"] == "Frequency of measurement in days."
    assert "field · rating (9)" not in row


def test_missing_evidence_and_mismatched_measurements_are_distinct():
    a = research.Step(topic="spring", tried=[], count=1, fit="supported")
    b = research.Step(topic="fall", tried=[], count=0, fit="missing")
    review = assessment.Audit(combination="incomplete", verify=["units", "units"])
    checks = assessment.compatibility([a, b], review)
    assert len(checks) == 2 and "1 of 2" in checks[0] and "units" in checks[1]
    b.fit = "partial"
    review.combination = "conflict"
    assert "conflict" in assessment.compatibility([a, b], review)[0]
    review.combination = "alternatives"
    assert not assessment.compatibility([a, b], review)
    assert assessment.compatibility([a, b], review, "change")


@pytest.mark.asyncio
async def test_gap_downgrades_a_model_supported_source_even_with_a_verbatim_quote():
    record = {"a": {"dct_title_s": "Satellite observations"}}
    result = research.Results(["a"], 1, record, 1, 1, {}, [], [], "", ["a"], [])
    review = verdict(decision(reason="resolution", part=contribution("Satellite observations")))
    p = provider.Provider()
    p.generate = AsyncMock(return_value=review)
    steps = [research.Step(topic="Satellite observations", tried=[], count=0)]
    await assessment.assess(p, "Satellite observations", research.State(), steps, result)
    assert steps[0].fit == "partial" and steps[0].gaps == ["resolution"]
    assert result.direct == [] and list(result.records) == ["a"]


def followup(**updates):
    args = dict(
        message="How often were they collected?",
        mode="ask",
        search_params="q=sampling&research_set=key",
        research=research.State(topic="sampling", references=["one", "two"], goal="Study sampling"),
        history=[
            dict(question="Observations?", answer="Two releases.", citation_ids=["one", "two"])
        ],
    )
    return service.Turn(**(args | updates))


@pytest.mark.asyncio
async def test_followup_checks_shortlist_and_current_filters_before_reading(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    monkeypatch.setattr(service.sets, "resolve", AsyncMock(return_value=["one"]))
    eligible = AsyncMock(return_value=[])
    monkeypatch.setattr(catalog, "eligible_ids", eligible)
    lookup = AsyncMock(side_effect=AssertionError)
    monkeypatch.setattr(catalog, "search_ids", lookup)
    monkeypatch.setattr(inspection, "details", lookup)
    p = provider.Provider()
    p.generate = AsyncMock(return_value=route())
    reply = await service.respond(followup(), [(catalog.CLASS_KEY, "Imagery")], p, visitor="test")
    assert reply.status == "empty" and not reply.citations
    assert (catalog.CLASS_KEY, "Imagery") in eligible.await_args.args[0]
    assert eligible.await_args.args[1] == ["one"]
    assert reply.research.references == ["one", "two"] and "research_set=key" in reply.search_url
    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_inspect_reopens_specific_cited_record_and_quotes_exact_source(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    monkeypatch.setattr(service.sets, "resolve", AsyncMock(return_value=["one", "two"]))
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(return_value=["two"]))
    monkeypatch.setattr(
        catalog, "evidence", AsyncMock(return_value={"two": {"dct_title_s": "Readings"}})
    )
    monkeypatch.setattr(
        inspection,
        "details",
        AsyncMock(
            return_value=({"two": {"dct_description_sm": ["Frequency is weekly."]}}, {"two": []})
        ),
    )
    monkeypatch.setattr(research, "passages", AsyncMock(return_value=({}, [])))
    monkeypatch.setattr(service.catalog_previews, "for_records", lambda ids: {})
    p = provider.Provider()
    summary = service.GroundedSummary(
        visual_ids=[],
        visual_answer=None,
        suggestions=[],
        claims=[
            dict(
                record_id="two",
                statement="Collected weekly.",
                field="dct_description_sm",
                quote="Frequency is weekly.",
            )
        ],
    )
    p.generate = AsyncMock(side_effect=[route(positions=[2]), summary])
    reply = await service.respond(followup(), [], p, visitor="test")
    assert reply.answer == "Collected weekly. [1]"
    assert [c.id for c in reply.citations] == ["two"]
    assert p.generate.await_args.args[0] == inspection.READ


@pytest.mark.asyncio
async def test_method_followup_without_citations_retains_context(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    p = provider.Provider()
    recommendation = "Check the sampling interval before aggregating."
    p.generate = AsyncMock(return_value=route(action="method", method=recommendation))
    turn = followup(
        history=[dict(question="Observations?", answer="No records.")],
        research=research.State(topic="sampling", goal="Check sampling"),
    )
    reply = await service.respond(turn, [], p)
    assert reply.answer == recommendation and not reply.citations and not reply.method
    assert "research_set=key" in reply.search_url and reply.research.goal == "Check sampling"
    assert not inspection.advice("Try https://example.org")


@pytest.mark.asyncio
async def test_change_of_topic_goes_to_planner_without_old_selection(monkeypatch):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    p = provider.Provider()
    p.generate = AsyncMock(
        side_effect=[
            route("search"),
            blueprint(
                action="clarify",
                intent="new",
                clarification="location",
                goal="Study a harbor",
                needs=[],
            ),
        ]
    )
    eligible = AsyncMock(side_effect=AssertionError)
    monkeypatch.setattr(catalog, "eligible_ids", eligible)
    reply = await service.respond(followup(message="Start over with a study of a harbor"), [], p)
    assert reply.status == "clarify" and reply.research.goal == "Study a harbor"
    eligible.assert_not_awaited()


def test_geographic_qualification_and_nested_states():
    a = research.Area(name="Richmond", parent="Virginia", kind="settlement")
    rows = {
        "a": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "West Virginia"},
        "b": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "California"},
        "c": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "Virginia"},
        "d": {"dct_title_s": "Statewide contours of Virginia"},
    }
    kept = geography.validate_area(rows, a)
    assert set(kept) == {"c", "d"}
    assert "coverage_note" in kept["d"] and "coverage_note" not in kept["c"]
    assert geography.state_match("West Virginia and Virginia", "Virginia")
    assert not geography.state_match("West Virginia", "Virginia")


@pytest.mark.asyncio
async def test_rank_late_evidence_and_interleave_independent_targets(monkeypatch):
    monkeypatch.delenv("CONVERSATION_MODEL_DIR", raising=False)
    rows = {str(i): {"dct_title_s": "Port atlas"} for i in range(15)}
    rows["late"] = {"dct_title_s": "Port erosion estimates", "dct_temporal_sm": "1981"}

    def group(data):
        return research.Results(
            list(data), len(data), data, len(data), None, {}, [], [], "", [], []
        )

    first = group(rows)
    second = group({"coast": {"dct_title_s": "Shoreline vectors"}})
    result = group({})
    await selection.select(
        result,
        [[first], [second]],
        [(target("erosion", 1980, 1990), None), (target("shoreline"), None)],
    )
    assert result.ids[:2] == ["late", "coast"]
    assert len(result.records) == 8
    assert "coast" not in result.candidates[0] and result.candidates[1] == ["coast"]
    assert set(result.records) == set(result.ids[:8])


@pytest.mark.asyncio
async def test_passage_selection_is_bound_to_source_and_target():
    row = {
        "dct_description_sm": "Map of Port. Contours every ten meters.",
        "ocr · scan": "invented",
    }
    index = assessment.packet(row)
    assert index[2] == ("dct_description_sm", "Contours every ten meters.")
    step = research.Step(topic="Contours", tried=[], count=0)
    check = await assessment.validate("b", row, step, [decision(passage=2)], index)
    assert check.fit == "supported" and check.excerpt == "Contours every ten meters."
    for decisions, reason in [
        ([decision(fit="rejected")], "missing_reason"),
        ([decision(fit="rejected", passage=0, reason="place")], "invalid_passage"),
        ([], "missing_decision"),
        ([decision(), decision()], "duplicate_decision"),
        ([decision(passage=3)], "invalid_passage"),
        ([decision(passage=0)], "invalid_passage"),
    ]:
        check = await assessment.validate("b", row, step, decisions, index)
        assert (check.fit, check.reason) == ("unchecked", reason)
    check = await assessment.validate(
        "b", row, step, [decision()], {1: ("dct_description_sm", "Map of another place.")}
    )
    assert check.reason == "invalid_passage"


@pytest.mark.asyncio
async def test_external_record_requires_topic_and_original_area_even_without_geo_filter(
    monkeypatch,
):
    monkeypatch.setenv("CONVERSATION_EXTERNAL_ENABLED", "true")
    a = research.Area(name="Cedar Cove", parent="Oregon", kind="feature")
    scope = [("q", "water")]
    reply = service.Reply(
        status="empty",
        answer="None",
        search_params=scope,
        search_url="/search",
        usage=provider.Usage(),
        research=research.state(scope, areas=[a], needs=[target("water quality")]),
    )
    titles = [
        "Water quality, Oregon",
        "Water quality at Cedar Cove, Florida",
        "Water supply at Cedar Cove, Oregon",
        "Water quality at Cedar Cove, Oregon",
    ]
    rows = [
        guidance.Destination(
            title=f"Provider · {t}", url=f"https://example.org/{i}", retrieved=True, detail=""
        )
        for i, t in enumerate(titles)
    ]
    monkeypatch.setattr(external, "lookup", AsyncMock(return_value=rows))
    await external.supplement(
        reply,
        service.Turn(message="Find water quality observations", mode="ask", allow_external=True),
        None,
    )
    assert reply.external_sources == [rows[-1]]
    assert external.terms(scope) == ("water", "")


@pytest.mark.asyncio
async def test_foreign_area_gets_no_automatic_us_guides():
    a = research.Area(name="France", parent="", kind="country")
    scope = [("q", "wetlands")]
    reply = service.Reply(
        status="empty",
        answer="None",
        search_params=scope,
        search_url="/search",
        usage=provider.Usage(),
        research=research.state(scope, areas=[a]),
    )
    await external.supplement(reply, service.Turn(message="Find wetlands", mode="ask"), None)
    assert not reply.external_sources


def test_retrieval_scoring_uses_only_known_positives_and_separates_losses():
    from scripts.benchmark_retrieval import compare, score

    plans = [dict(project=n) for n in ("one", "two", "three")]
    judgments = [
        dict(project="one", records=[dict(id="x", grade=2), dict(id="y", grade=3)]),
        dict(project="two", records=[dict(id="z", grade=1)]),
    ]
    rows = [
        dict(project="one", retrieved=["other", "y"], reviewed=["other"]),
        dict(project="two", retrieved=["z"], reviewed=["z"]),
        dict(project="three", retrieved=[], reviewed=[], skipped=True),
    ]
    base = score(rows, plans, judgments)
    assert base["known_projects"] == 1 and base["known_records"] == 2
    assert base["stages"]["retrieved"]["recall"] == 0.5
    assert base["stages"]["retrieved"]["mrr"] == 0.5
    assert base["stages"]["retrieved"]["unjudged"] == 1
    assert base["stages"]["reviewed"]["projects_hit"] == 0
    rows[0]["reviewed"] = ["y"]
    assert compare(score(rows, plans, judgments), base)["changes"]["reviewed"]["gained"] == ["one"]
    for bad in (rows[:2], rows + rows[:1], [dict(rows[0], reviewed=["x"]), *rows[1:]]):
        with pytest.raises(ValueError):
            score(bad, plans, judgments)


@pytest.mark.asyncio
async def test_locality_and_record_type_do_not_establish_partial_relevance():
    step = research.Step(
        topic="Harbor City ferry route layer",
        tried=["ferry routes", "Harbor City"],
        count=0,
        probes=[
            research.Probe(
                operation="initial",
                term="ferry routes",
                hits=2,
                candidates=2,
                area="Harbor City, Maine",
                years=[],
                filters=[],
            )
        ],
    )
    record = {"a": {"dct_title_s": "City sewer layer", "dct_description_sm": "Harbor City, Maine"}}

    async def validate(fit):
        return await assessment.validate(
            "a", record["a"], step, [decision(fit=fit, passage=2)], assessment.packet(record["a"])
        )

    for fit in ("supported", "partial"):
        check = await validate(fit)
        assert (check.fit, check.reason, check.origin) == (
            "rejected",
            "subject_unverified",
            "validation",
        )
    record["a"]["dct_title_s"] = "Passenger ferry terminals"
    assert (await validate("partial")).reason == "component_unverified"


def test_live_rows_preserve_clarification_and_separate_image_leads():
    from scripts.benchmark_retrieval import live_row

    reply = dict(steps=[], citations=[], visual_matches=[])
    assert live_row("a", reply)["skipped"]
    reply.update(steps=[{}])
    with pytest.raises(ValueError):
        live_row("a", reply)
    reply.update(
        retrieval=dict(retrieved=["a", "b"], reviewed=["a"], selected=["a"]),
        citations=[dict(id="a")],
        visual_matches=[dict(id="a"), dict(id="b")],
    )
    reply["steps"] = [
        dict(
            assessments=[
                dict(
                    id="a",
                    fit="partial",
                    reason="place",
                    origin="validation",
                    excerpt="Not exported",
                )
            ]
        )
    ]
    row = live_row("a", reply)
    assert row["assessments"] == [
        dict(target=1, id="a", fit="partial", reason="place", origin="validation")
    ]
    assert row["selected"] == ["a"] and row["presented"] == ["a", "b"]


def test_topic_tokens_account_for_plural_and_compound_forms():
    assert assessment.topic_terms("river valleys and water bodies") == assessment.topic_terms(
        "river valley and water body"
    )
    step = research.Step(topic="Coastal breakwaters", tried=[], count=0)
    assert assessment.topic_match(step, {}, "Built a break water along the harbor.")


@pytest.mark.asyncio
async def test_original_feature_is_checked_before_review_limit(monkeypatch):
    area = research.Area(name="Coral Inlet", parent="Florida", kind="feature")
    records = {
        str(i): {"dct_title_s": f"Harbor chart {i}", "dct_spatial_sm": "Florida"} for i in range(12)
    }
    records["11"]["dct_title_s"] = "Coral Inlet chart"
    monkeypatch.setattr(catalog, "search_ids", AsyncMock(return_value=(list(records), 12)))
    monkeypatch.setattr(catalog, "evidence", AsyncMock(return_value=records))
    monkeypatch.setattr(research, "passages", AsyncMock(return_value=({}, [])))
    result = await research.retrieve([("q", "chart")], "", None, None, experiment=False, area=area)
    assert result.ids == result.direct == list(result.records) == ["11"]
    assert result.filtered and result.total == 1


@pytest.mark.asyncio
async def test_unknown_date_is_not_evidence_of_requested_period(monkeypatch):
    rows = [dict(title="Forests of Vermont", url="https://www.loc.gov/item/test/")]
    monkeypatch.setattr(external, "read", AsyncMock(return_value={"results": rows}))
    assert not await external.search("LOC", "forests", "Vermont", "1920", "1940")
    rows[0]["date"] = "1935"
    assert len(await external.search("LOC", "forests", "Vermont", "1920", "1940")) == 1


@pytest.mark.asyncio
async def test_missing_encoder_keeps_the_lexical_ranking(monkeypatch):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "unavailable")

    def fail(texts):
        raise OSError

    monkeypatch.setattr(selection, "similarity", fail)
    rows = {"a": {"dct_title_s": "Bridge"}, "b": {"dct_title_s": "Quarries"}}
    pool = research.Results(list(rows), 2, rows, 2, None, {}, [], [], "", [], [])
    ids, _ = await selection.rank([pool], target("Quarries"), None)
    assert ids == ["b", "a"]


def test_incidental_reference_does_not_establish_a_partial_material_match():
    step = research.Step(
        topic="Historic harbor shipping manifests",
        tried=["shipping manifests", "shipping"],
        count=0,
    )
    row = {"dct_title_s": "Harbor administration"}
    assert not assessment.topic_match(step, row, "Fees for shipping cargo.", partial=True)
    assert assessment.topic_match(step, row, "Includes shipping manifests from 1930.", partial=True)
    assert assessment.topic_match(
        step, {"dct_title_s": "Shipping records"}, "Partial coverage.", partial=True
    )


def test_new_cohort_has_ten_distinct_pairs_outside_frozen_retrieval_benchmark():
    from scripts.benchmark_retrieval import read
    from scripts.evaluate_research import project_prompts

    originals = project_prompts("original50")
    unseen = project_prompts("v8")
    assert project_prompts("all") == originals + unseen
    assert len(unseen) == 10 and len(originals) == 50
    assert {c["question"] for c in originals}.isdisjoint(c["question"] for c in unseen)
    assert [c["project"] for c in originals] == [r["project"] for r in read("research_replay")]


def synonym_step():
    return research.Step(
        topic="Seaport motor vehicle collisions",
        tried=["motor vehicle collisions", "transportation"],
        count=0,
        probes=[
            research.Probe(
                operation="initial",
                term="motor vehicle collisions",
                hits=4,
                candidates=2,
                area="Seaport",
                years=[],
                filters=[],
            )
        ],
    )


def synonym_pick(**changes):
    terms = dict(
        requested="motor vehicle collisions", catalog_term="car crashes", relation="equivalent"
    )
    return decision(
        terminology=assessment.Terminology(**{**terms, **changes}),
        part=contribution("motor vehicle collisions", "Car crashes"),
    )


def synonym_review(**changes):
    return verdict(synonym_pick(**changes))


@pytest.mark.parametrize(
    "changes",
    [
        dict(requested="vehicle collision"),
        dict(requested="transportation"),
        dict(requested="Seaport"),
        dict(catalog_term="automobile wrecks"),
        dict(catalog_term="port"),
        dict(relation="literal"),
    ],
)
def test_equivalence_requires_two_grounded_subjects(changes):
    assert (
        assessment.subject_pair(
            synonym_pick(**changes).terminology, synonym_step(), "Car crashes in Seaport"
        )
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("score", "expected"), [(0.83, True), (0.24, False)])
async def test_terminology_check_changes_only_subject_gate(monkeypatch, score, expected):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "local")

    def vectors(texts):
        assert texts == ["motor vehicle collisions", "car crashes"]
        return [[1, 0], [score, (1 - score**2) ** 0.5]]

    monkeypatch.setattr(assessment.enrichment, "vectors", vectors)
    rows = {"r": {"dct_title_s": "Car crashes in Seaport"}}
    steps = [synonym_step()]
    passages = assessment.packet(rows["r"])

    async def verify():
        return await assessment.validate("r", rows["r"], steps[0], [synonym_pick()], passages)

    check = await verify()
    assert (check.fit == "supported") == expected and check.semantic == expected
    if not expected:
        assert check.reason == "terms_unverified"
    rows["r"]["dct_title_s"] = "A different title"
    assert (await verify()).reason == "invalid_passage"


@pytest.mark.asyncio
async def test_semantic_evidence_still_respects_coverage_and_preserves_quote(monkeypatch):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "local")
    monkeypatch.setattr(assessment.enrichment, "vectors", lambda texts: [[1.0, 0.0] for t in texts])
    rows = {
        "r": {
            "dct_title_s": "Car crashes reported annually",
            "coverage_note": "Regional lead only.",
        }
    }
    result = research.Results(["r"], 1, rows, 1, 1, {}, [], [], "", [], [])
    steps = [synonym_step()]
    model = provider.Provider()
    model.generate = AsyncMock(return_value=synonym_review())
    await assessment.assess(model, "Can I study collisions?", research.State(), steps, result)
    assert result.semantic_ids == ["r"]
    assert steps[0].fit == "partial" and steps[0].gaps == ["place"]
    assert result.quotes["r"] == ("dct_title_s", "Car crashes reported annually")
    assert model.generate.await_args.args[1]["targets"][0]["suggested_passages"] == [1]
    assert model.generate.await_count == 1


@pytest.mark.asyncio
async def test_component_cannot_supply_full_support_and_incidental_match_is_excluded():
    row = {"dct_title_s": "Car crashes in Seaport"}
    step = research.Step(topic="crashes", tried=[], count=0)

    async def check(relation):
        return await assessment.validate(
            "r", row, step, [synonym_pick(relation=relation)], assessment.packet(row)
        )

    assert (await check("incidental")).fit == "rejected"
    assert (await check("component")).fit != "supported"
    assert (await check("component")).reason == "component_unverified"


def test_passage_suggestions_are_record_local_and_bounded(monkeypatch):
    monkeypatch.setattr(assessment.enrichment, "vectors", lambda texts: [[1.0, 0.0] for t in texts])
    passages = assessment.packet(
        dict(dct_title_s="Title", dct_description_sm="First. Second. Third. Fourth.")
    )
    target = {}
    assessment.suggest([target], passages, [synonym_step()])
    assert len(target["suggested_passages"]) == 3
    assert set(target["suggested_passages"]) <= passages.keys()


@pytest.mark.asyncio
async def test_semantic_outage_keeps_literal_evidence(monkeypatch):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "local")

    def missing(texts):
        raise OSError

    monkeypatch.setattr(assessment.enrichment, "vectors", missing)
    rows = {
        "a": {"dct_title_s": "Car crashes in Seaport"},
        "b": {"dct_title_s": "Motor vehicle collisions"},
    }
    result = research.Results(list(rows), 2, rows, 2, 2, {}, [], [], "", [], [])
    model = provider.Provider()
    model.generate = AsyncMock(side_effect=[synonym_review(), verdict(decision())])
    await assessment.assess(model, "Show me collisions", research.State(), [synonym_step()], result)
    assert list(result.records) == ["b"] and not result.semantic_ids


def review_fixture(count):
    rows = {str(n): {"dct_title_s": f"Observation {n}"} for n in range(count)}
    return research.Results(list(rows), count, rows, count, count, {}, [], [], "", [], [])


@pytest.mark.asyncio
async def test_eight_isolated_reviews_keep_every_match_in_catalog_order():
    result = review_fixture(8)
    step = research.Step(topic="Observations", tried=[], count=0)
    model = provider.Provider()
    active = peak = 0
    seen = []

    async def generate(prompt, context, schema, **kwargs):
        nonlocal active, peak
        assert set(context) == {"goal", "area", "years", "targets", "record"}
        ((number, field, title),) = context["record"]["passages"]
        assert number == 1 and field == "dct_title_s"
        seen.append(title)
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01 if title == "Observation 0" else 0)
        active -= 1
        return verdict(decision())

    model.generate = generate
    await assessment.assess(model, "Find observations", research.State(), [step], result)
    assert sorted(seen) == [f"Observation {n}" for n in range(8)]
    assert 1 < peak <= 3 and step.count == 8
    assert step.sources == result.direct == result.ids
    assert [a.id for a in step.assessments] == result.ids


@pytest.mark.asyncio
async def test_rejections_are_target_specific_and_comparison_cannot_discard_sources():
    result = review_fixture(4)
    result.candidates = [["0", "1", "2", "3"], ["0", "1"]]
    steps = [research.Step(topic=t, tried=[], count=0) for t in ("spring", "fall")]
    model = provider.Provider()
    model.generate = AsyncMock(
        side_effect=[
            verdict(decision(), decision(2, fit="rejected", reason="vintage")),
            verdict(decision(fit="rejected", reason="off_topic"), decision(2)),
            verdict(decision(fit="rejected", reason="no_evidence", passage=0)),
            TimeoutError(),
            provider.Unavailable(),
        ]
    )
    audit = await assessment.assess(model, "Compare seasons", research.State(), steps, result)
    assert result.inspected == 3
    assert model.generate.await_count == 5
    comparison = model.generate.await_args.args[1]["sources"]
    assert [[a["id"] for a in s["evidence"]] for s in comparison] == [["0"], ["1"]]
    assert audit.combination == "unverified" and result.direct == ["0", "1"]
    assert [a.reason for a in steps[0].assessments] == [
        "none",
        "off_topic",
        "no_evidence",
        "timeout",
    ]
    assert steps[0].assessments[-1].fit == "unchecked"
    rejection = steps[1].assessments[0]
    assert rejection.fit == "rejected" and rejection.reason == "vintage"
    assert rejection.excerpt == "Observation 0" and rejection.detail
    assert list(result.records) == ["0", "1"] and result.components == [["0"], ["1"]]


@pytest.mark.asyncio
async def test_budget_exhaustion_cancels_outstanding_checks():
    step = research.Step(topic="Observations", tried=[], count=0)
    model = provider.Provider()
    cancelled = asyncio.Event()

    async def generate(prompt, context, schema, **kwargs):
        if context["record"]["passages"][0][-1] == "Observation 1":
            raise provider.BudgetExceeded
        try:
            await asyncio.sleep(5)
        finally:
            cancelled.set()

    model.generate = generate
    with pytest.raises(provider.BudgetExceeded):
        await assessment.assess(model, "Study", research.State(), [step], review_fixture(3))
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_record_calls_each_reserve_and_stop_at_limit(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    reserve = AsyncMock(side_effect=provider.Unavailable)
    monkeypatch.setattr(provider, "reserve", reserve)
    model = provider.Provider()
    for _ in range(8):
        with pytest.raises(provider.Unavailable):
            await model.generate("test", {}, assessment.RecordReview, record_review=True)
    with pytest.raises(provider.BudgetExceeded):
        await model.generate("test", {}, assessment.RecordReview, record_review=True)
    assert reserve.await_count == 8 and model.calls == model.record_calls == 8


def test_passages_preserve_initials_abbreviations_and_overlapping_words():
    value = "Dr. E. N. Finch measured 4.2 m at Mt. Alder. Survey notes follow."
    assert list(assessment.fragments(value)) == [value.split(" Survey")[0], "Survey notes follow."]
    sentence = "A " * 146 + "coastal sediment transport and erosion events during storms."
    passages = list(assessment.fragments(sentence))
    assert len(passages) == 2 and all(len(s) <= 300 and s in sentence for s in passages)
    assert "coastal sediment transport" in passages[1]
    assert "".join(assessment.fragments("z" * 800)) == "z" * 800


@pytest.mark.asyncio
async def test_full_pool_qualifies_beyond_first_catalog_page(monkeypatch):
    area = research.Area(name="Blue Cove", parent="Maine", kind="feature")
    rows = {str(i): {"dct_title_s": "Inlet plan", "dct_spatial_sm": "Maine"} for i in range(48)}
    rows["45"]["dct_title_s"] = "Blue Cove inlet plan"

    async def search(scope, limit):
        return list(rows)[:limit], len(rows)

    async def evidence(ids, **kwargs):
        return {i: rows[i] for i in ids}

    monkeypatch.setattr(catalog, "search_ids", search)
    monkeypatch.setattr(catalog, "evidence", evidence)
    monkeypatch.setattr(research, "passages", AsyncMock(return_value=({}, [])))
    result = await research.retrieve(
        [("q", "inlet")], "", None, None, experiment=False, full_pool=True, area=area
    )
    assert result.ids == ["45"] and result.catalog_total == 48


@pytest.mark.asyncio
async def test_sparse_probes_use_second_alternative_with_scope_intact(monkeypatch):
    monkeypatch.delenv("CONVERSATION_MODEL_DIR", raising=False)
    calls = []

    async def retrieve(scope, *args, **kwargs):
        calls.append(dict(scope))
        rows = {"x": {"dct_title_s": "Harbor currents"}} if dict(scope)["q"] == "tidal flow" else {}
        return research.Results(
            list(rows), len(rows), rows, len(rows), len(rows), {}, [], [], "", list(rows), []
        )

    monkeypatch.setattr(research, "retrieve", retrieve)
    model = provider.Provider()
    model.generate = AsyncMock(return_value=investigation.Decisions(calls=[]))
    need = target("currents", 1975, 1990).model_copy(update={"retries": ["tides", "tidal flow"]})
    start = catalog.YEAR + "[start]"
    scope = [(start, "1980"), (catalog.CLASS_KEY, "Maps"), (catalog.SPATIAL, "Maine")]
    p = blueprint(needs=[need], time_role="publication")
    r, _, steps = await investigation.investigate(scope, [], p, "", model, "", None)
    assert steps[0].tried == ["currents", "tides", "tidal flow"] and r.ids == ["x"]
    assert all(
        dict(scope).items() <= c.items() and c[catalog.YEAR + "[end]"] == "1990" for c in calls
    )


@pytest.mark.asyncio
async def test_ranking_defers_duplicate_editions_but_keeps_other_dates(monkeypatch):
    monkeypatch.delenv("CONVERSATION_MODEL_DIR", raising=False)
    result = review_fixture(10)
    for row in result.records.values():
        row.update(dct_title_s="Observation atlas", dct_issued_s="1910")
    result.records["9"]["dct_issued_s"] = "1920"
    result.records["8"]["dct_format_s"] = "GeoTIFF"
    ids, _ = await selection.rank([result], target("Observations"), None)
    assert ids[:3] == ["0", "8", "9"] and set(ids) == set(result.ids)


def scope_step(topic, term):
    return research.Step(
        topic=topic,
        tried=[term],
        count=0,
        probes=[
            research.Probe(
                operation="initial",
                term=term,
                hits=1,
                candidates=1,
                area="Cedar",
                years=["2001", "2015"],
                filters=["Tables"],
            )
        ],
    )


@pytest.mark.asyncio
async def test_identical_needs_get_one_verdict_only_within_same_scope(monkeypatch):
    monkeypatch.delenv("CONVERSATION_MODEL_DIR", raising=False)
    steps = [scope_step("Observations", "observations") for _ in range(3)]
    steps[2].probes[0].years = ["1980", "1990"]
    model = provider.Provider()
    model.generate = AsyncMock(
        return_value=verdict(decision(), decision(3, fit="rejected", reason="vintage"))
    )
    result = review_fixture(1)
    await assessment.assess(model, "Study", research.State(), steps, result)
    assert [t["target"] for t in model.generate.await_args.args[1]["targets"]] == [1, 3]
    assert [s.fit for s in steps] == ["supported", "supported", "missing"]
    assert steps[0].assessments == steps[1].assessments


@pytest.mark.asyncio
async def test_peer_passage_rechecked_without_transferring_rejections_or_unrelated_subjects(
    monkeypatch,
):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "local")
    monkeypatch.setattr(assessment.enrichment, "vectors", lambda texts: [[1.0, 0.0] for _ in texts])
    steps = [
        scope_step(topic, term)
        for topic, term in [
            ("Annual snow totals", "snow totals"),
            ("Totals of snow", "snow totals"),
            ("Rain totals", "rain totals"),
            ("Snow totals per station", "snow totals"),
        ]
    ]
    result = review_fixture(1)
    result.records["0"] = {
        "dct_title_s": "Annual bulletin",
        "dct_description_sm": "Snow totals by station.",
    }
    model = provider.Provider()
    model.generate = AsyncMock(
        return_value=verdict(
            decision(passage=2),
            decision(2),
            decision(3),
            decision(4, fit="rejected", reason="scope"),
        )
    )
    await assessment.assess(model, "Study", research.State(), steps, result)
    assert [s.fit for s in steps] == ["supported", "supported", "missing", "missing"]
    assert steps[1].assessments[0].excerpt == "Snow totals by station."
    assert steps[1].assessments[0].origin == "validation"
    assert steps[2].assessments[0].reason == "subject_unverified"
    assert steps[3].assessments[0].reason == "scope"


def test_peer_hints_require_compatible_scope_even_with_identical_vectors(monkeypatch):
    monkeypatch.setenv("CONVERSATION_MODEL_DIR", "local")
    monkeypatch.setattr(assessment.enrichment, "vectors", lambda texts: [[1.0, 0.0] for _ in texts])
    steps = [
        scope_step(f"Port entries {word}", "ships")
        for word in ("total", "count", "daily", "weekly", "volume", "2010")
    ]
    steps[2].probes[0].area = "Reed"
    steps[3].probes[0].filters = ["Maps"]
    steps[4].time_role = "publication"
    assert assessment.related_needs(steps) == {
        0: {1},
        1: {0},
        2: set(),
        3: set(),
        4: set(),
        5: set(),
    }


@pytest.mark.asyncio
async def test_partial_requires_verified_material_and_use():
    step = scope_step("Monthly ridership by route", "ridership")
    row = {"dct_title_s": "Ridership by route"}
    for part in [
        None,
        contribution("bus fares", "Ridership"),
        contribution("ridership", "invented ridership"),
        contribution("ridership").model_copy(update={"use": "Read the report"}),
    ]:
        check = await assessment.validate(
            "x",
            row,
            step,
            [decision(fit="partial", reason="vintage", part=part)],
            assessment.packet(row),
        )
        assert check.reason == "component_unverified" and check.fit == "rejected"
    valid = contribution("ridership", "Ridership by route")
    check = await assessment.validate(
        "x",
        row,
        step,
        [decision(fit="partial", reason="vintage", part=valid)],
        assessment.packet(row),
    )
    assert (check.fit, check.use, check.material) == ("partial", valid.use, valid.material)


@pytest.mark.asyncio
async def test_repair_prioritizes_invalid_and_rechecks_only_failed_need():
    result = review_fixture(1)
    steps = [research.Step(topic=t, tried=[], count=0) for t in ("levels", "volumes")]
    model = provider.Provider()
    model.generate = AsyncMock(
        side_effect=[
            verdict(decision(), decision(2, 77)),
            verdict(decision(1, fit="rejected", reason="off_topic"), decision(2)),
            assessment.Audit(combination="unverified", verify=[]),
        ]
    )
    await assessment.assess(model, "Study", research.State(), steps, result)
    retry = model.generate.await_args_list[1]
    assert [t["target"] for t in retry.args[1]["targets"]] == [2]
    assert not retry.kwargs["record_review"]
    assert steps[0].fit == steps[1].fit == "supported"
    assert steps[1].assessments[0].rechecked_from == "invalid_passage"
    assert steps[0].assessments[0].rechecked_from is None


@pytest.mark.asyncio
@pytest.mark.parametrize("spent,expected", [(0, 2), (4, 1), (5, 0)])
async def test_repair_uses_only_spare_general_calls_and_preserves_failure(spent, expected):
    model = provider.Provider()
    model.calls = spent
    model.generate = AsyncMock(return_value=verdict(decision(), decision()))
    result = review_fixture(4)
    steps = [research.Step(topic="counts", tried=[], count=0)]
    await assessment.assess(model, "Study", research.State(), steps, result)
    assert model.generate.await_count == 4 + expected
    assert sum(bool(a.rechecked_from) for a in steps[0].assessments) == expected
    assert not result.records and steps[0].fit == "unchecked"


@pytest.mark.asyncio
async def test_second_check_budget_exhaustion_stops_turn():
    model = provider.Provider()
    model.generate = AsyncMock(side_effect=[verdict(), provider.BudgetExceeded()])
    with pytest.raises(provider.BudgetExceeded):
        await assessment.assess(
            model, "Study", research.State(), [scope_step("gates", "gates")], review_fixture(1)
        )


def test_retry_queue_keeps_only_malformed_decisions():
    def item(fit, reason):
        return assessment.outcome("a", {}, fit, reason)

    miss = item("rejected", "subject_unverified")
    rows = [
        {0: miss},
        {0: item("rejected", "place")},
        {0: miss, 1: item("supported", "none")},
        {0: miss},
        {0: item("unchecked", "duplicate_decision")},
    ]
    assert list(assessment.retry_queue(rows)) == [(4, [0])]


def test_local_window_promotes_material_but_respects_jobs_and_cutoff():
    ids = list(map(str, range(14)))
    rows = {rid: dict(dct_title_s="Broad inventory") for rid in ids}
    rows["8"]["dct_title_s"] = "Ferry timetable"
    rows["10"]["dct_title_s"] = "Ferry timetable"
    rows["11"]["dct_title_s"] = "Ferry timetable"
    rows["11"]["dct_issued_s"] = "1941"
    rows["12"]["dct_title_s"] = "Ferry timetable"
    groups = [[rid for rid in ids if rid != "1"], ["1"]]
    order = selection.review_order(
        ids, groups, rows, [(target("ferry timetable"), None), (target("docks"), None)]
    )
    assert order[:3] == ["8", "1", "11"]
    assert order[12:] == ids[12:] and sorted(order) == sorted(ids)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "title,kind",
    [
        ("Reservoir depth measurements", "component"),
        ("Reservoir-depth measurements", "wording"),
        ("Reservoir filling", None),
        ("Reservoir depth excluded", None),
        ("Cedar in 2015", None),
    ],
)
async def test_component_recovery_requires_extractive_material(title, kind):
    step = scope_step("Monthly reservoir depth and temperature", "reservoir depth")
    result = review_fixture(1)
    result.records["0"] = {"dct_title_s": title}
    model = provider.Provider()
    model.generate = AsyncMock(return_value=verdict(decision(fit="partial", reason="resolution")))
    await assessment.assess(model, "Study", research.State(), [step], result)
    check = step.assessments[0]
    assert check.repair == kind
    assert model.generate.await_count == 1
    assert not result.direct and not step.count
    if kind:
        assert check.validation_issue == "missing_contribution"
        assert check.fit == "partial" and check.reason == "resolution"
        assert check.material in title and check.requirement in step.topic
        assert step.gaps == ["resolution"] and step.sources == ["0"]
        assert check.material in check.use
    else:
        assert not step.sources and not result.records


@pytest.mark.asyncio
async def test_local_repairs_preserve_rejections_and_discard_unsafe_use():
    step = scope_step("Reservoir depth by season", "reservoir depth")
    row = {"dct_title_s": "Reservoir depth", "coverage_note": "Partial overlap"}
    part = contribution("reservoir depth").model_copy(
        update={"use": "Visit https://example.org for depth"}
    )
    for fit, reason in [
        ("rejected", "background"),
        ("rejected", "place"),
        ("partial", "incidental"),
        ("partial", "scope"),
    ]:
        item = decision(fit=fit, reason=reason, part=part)
        check = await assessment.validate("x", row, step, [item], assessment.packet(row))
        repaired = assessment.recover_component(check, step, components=False)
        if reason == "scope":
            assert check.validation_issue == "invalid_use" and not check.use
            assert repaired.fit == "partial" and repaired.reason == "place"
            assert repaired.repair == "wording" and "https" not in repaired.use
        else:
            assert repaired is check and repaired.fit == "rejected"
            assert assessment.recover_component(check, step) is check


@pytest.mark.asyncio
async def test_missing_explanation_distinct_from_no_evidence():
    step = scope_step("Cedar precipitation intensity", "precipitation intensity")
    row = {"dct_title_s": "Precipitation averages"}
    for part, issue in [
        (None, "missing_contribution"),
        (contribution("invented measure"), "requirement_unverified"),
        (contribution("precipitation", "fictional"), "material_unverified"),
        (contribution("intensity", "averages"), "alignment_unverified"),
    ]:
        item = decision(fit="partial", reason="scope", part=part)
        check = await assessment.validate("x", row, step, [item], assessment.packet(row))
        assert check.validation_issue == issue
        assert check.reason == "component_unverified" and check.limitation == "scope"
        assert assessment.recover_component(check, step) is check


def test_frozen_replay_isolates_rules_and_excludes_unknowns():
    from scripts.benchmark_components import evaluate

    step = scope_step("Monthly reservoir depth", "reservoir depth")
    case = dict(
        project="Test",
        ids=["x", "y", "z"],
        steps=[step.model_dump()],
        records={
            i: {"dct_title_s": t}
            for i, t in zip("xyz", ["Reservoir depth", "Reservoir-depth", "Water"], strict=True)
        },
    )
    checks = []
    for rid, row in case["records"].items():
        a = assessment.outcome(
            rid,
            row,
            "rejected",
            "background",
            origin="validation",
            field="dct_title_s",
            quote=row["dct_title_s"],
        )
        if rid == "z":
            a.fit = "partial"
            a.reason = "scope"
            a.rechecked_from = "subject_unverified"
        checks.append(dict(target=1, **a.model_dump()))
    frozen = dict(
        project="Test",
        retrieved=case["ids"],
        reviewed=case["ids"],
        selected=["z"],
        direct=[],
        assessments=checks,
    )
    labels = [dict(project="Test", records=[dict(id="x", grade=2), dict(id="z", grade=1)])]
    report = evaluate([case], [frozen], [dict(project="Test")], labels)
    assert {key: r["rankings"][0]["selected"] for key, r in report.items()} == {
        "baseline": ["z"],
        "components": ["x", "z"],
        "wording": ["y", "z"],
        "malformed_only": [],
        "combined": ["x", "y"],
    }
    assert report["combined"]["precision"] == report["combined"]["pooled_f1"] == 1
    assert frozen["selected"] == ["z"]
    case["records"]["x"]["dct_title_s"] = "Changed"
    with pytest.raises(ValueError, match="Evidence changed"):
        evaluate([case], [frozen], [dict(project="Test")], labels)


@pytest.mark.parametrize(
    "role,issued,coverage,field",
    [
        ("publication", "1990", "2005", "dct_issued_s"),
        ("observation", "1990", "2005", None),
        ("publication", "2001", "1970-1980", None),
        ("observation", "2001", "1970-1980", "dct_temporal_sm"),
        ("observation", "1970", "1998–2001", None),
        ("observation", "1970", "Updated 1993", None),
        ("observation", "1970", "2016-05-28", "dct_temporal_sm"),
        ("publication", "2019-02-29", "2005", None),
        ("publication", "2010-1990", "2005", None),
        ("event", "1970", "1970", None),
        ("attribute", "1970", "1970", None),
    ],
)
def test_local_dates_require_explicit_coverage_for_the_right_role(role, issued, coverage, field):
    step = scope_step("Port records", "port")
    step.time_role = role
    row = dict(dct_issued_s=issued, dct_temporal_sm=coverage, gbl_indexYear_im="1970")
    local = assessment.local_verdict("r", row, step)
    if field:
        assert local.fit == "rejected" and local.field == field and local.excerpt == row[field]
        assert local.fact == "date_conflict"
    else:
        assert local is None


@pytest.mark.asyncio
async def test_local_facts_skip_paid_review_and_never_claim_direct_support():
    step = scope_step("Cedar reservoir depths", "reservoir depths")
    step.probes[0].years = ["", ""]
    step.probes[0].filters = []
    row = dict(dct_title_s="Reservoir depths in Cedar", dct_accessRights_s="Public")
    model = provider.Provider()
    model.generate = AsyncMock()
    result = review_fixture(1)
    result.records["0"] = row
    await assessment.assess(model, "Study", research.State(), [step], result)
    model.generate.assert_not_awaited()
    assert step.fit == "partial" and not result.direct
    assert step.assessments[0].fact == "title_input"
    assert step.assessments[0].material == "Reservoir depths"
    for changes in [
        dict(dct_description_sm="Does not include the requested material"),
        dict(dct_title_s="Reservoir depths in a different place"),
        dict(dct_accessRights_s="Restricted"),
        dict(coverage_note="Partial overlap"),
    ]:
        assert assessment.local_verdict("r", row | changes, step) is None
    step.topic += " by season"
    assert assessment.local_verdict("r", row, step) is None


@pytest.mark.asyncio
async def test_only_unresolved_need_uses_model_and_timeout_preserves_date():
    steps = [scope_step("Port records", "port") for _ in range(2)]
    steps[0].time_role = "publication"
    steps[1].time_role = "observation"
    result = review_fixture(1)
    result.records["0"].update(dct_issued_s="1990", dct_temporal_sm="2009")
    model = provider.Provider()
    model.generate = AsyncMock(side_effect=TimeoutError)
    await assessment.assess(model, "Study", research.State(), steps, result)
    assert [s["target"] for s in model.generate.await_args.args[1]["targets"]] == [2]
    assert [s.assessments[0].reason for s in steps] == ["date_conflict", "timeout"]


def test_paired_review_distinguishes_citation_and_interpretation_changes():
    from scripts.benchmark_consistency import compare_decisions, raw_decisions

    case = dict(
        project="Test", records={"r": {"dct_title_s": "Harbors", "dct_description_sm": "Harbors"}}
    )

    def sample(passages, fit):
        items = [
            dict(target=n, fit=fit, passage=value, reason="scope")
            for n, value in enumerate(passages, 1)
        ]
        return raw_decisions(case, [dict(id="r", retry=False, decisions=items)])

    left = sample([1, 2, 0], "partial")
    right = sample([1, 1, 1], "rejected")
    stats = compare_decisions(left, right)
    assert stats["eligibility_changes"] == {"same": 1, "different": 1, "unavailable": 1}
    assert stats["same_passage_rate"] == 0.5 and stats["eligibility_agreement"] == 0
    with pytest.raises(ValueError, match="manifest"):
        compare_decisions(left, sample([1], "partial"))
    with pytest.raises(ValueError, match="Incomplete"):
        raw_decisions(case, [])


def test_selection_agreement_distinguishes_shared_misses_and_useful_results():
    from scripts.benchmark_consistency import compare_runs

    def run(ids):
        return [
            dict(
                project="P",
                reviewed=list("abc"),
                selected=ids,
                assessments=[
                    dict(id=i, target=1, fit="partial" if i in ids else "rejected") for i in "abc"
                ],
            )
        ]

    labels = [dict(project="P", records=[dict(id="a", grade=2)])]
    result = compare_runs(run(["a"]), run(["b"]), [dict(project="P")], labels)
    assert result["record_agreement"] == pytest.approx(1 / 3)
    assert result["selected_jaccard"] == 0
    assert result["before"]["project_coverage"] == 1
    assert result["after"]["project_coverage"] == 0
    assert result["after"]["precision"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("answer_mode", ["claims", "failure", "only_leads"])
async def test_hybrid_groups_protect_answer_and_preserve_leads(monkeypatch, answer_mode):
    monkeypatch.setenv("CONVERSATION_RESEARCH_ENABLED", "true")
    monkeypatch.setenv("CONVERSATION_HYBRID_EVIDENCE", "true")
    monkeypatch.setenv("CONVERSATION_EVALUATION_ENABLED", "true")
    result = review_fixture(4)
    steps = [scope_step("Channel depths", "depth"), scope_step("Wave height", "waves")]
    monkeypatch.setattr(
        investigation, "investigate", AsyncMock(return_value=(result, [("q", "channel")], steps))
    )
    monkeypatch.setattr(inspection, "expand", AsyncMock())
    monkeypatch.setattr(
        service.catalog_previews, "for_records", lambda ids: {k: "/preview/" + k for k in ids}
    )

    def check(rid, fit):
        return assessment.outcome(
            rid,
            result.records[rid],
            fit,
            {
                "partial": "scope",
                "supported": "none",
                "rejected": "background",
                "unchecked": "invalid_passage",
            }[fit],
            field="dct_title_s",
            quote=f"Observation {rid}",
        )

    from app.services.conversation import hybrid

    checks = [
        {0: check("0", "partial")},
        {
            0: check("1", "partial"),
            1: check("1", "partial" if answer_mode == "only_leads" else "supported"),
        },
        {0: check("2", "rejected")},
        {1: check("3", "unchecked")},
    ]
    monkeypatch.setattr(hybrid, "review", AsyncMock(return_value=checks))
    model = provider.Provider()
    summary = service.GroundedSummary(
        visual_ids=[],
        visual_answer=None,
        suggestions=[],
        claims=[
            dict(
                record_id=str(i),
                field="dct_title_s",
                statement=f"Observation {i}",
                quote=f"Observation {i}",
            )
            for i in range(4)
        ],
    )
    model.generate = AsyncMock(
        side_effect=[blueprint(), TimeoutError() if answer_mode == "failure" else summary]
    )
    reply = await service.respond(
        service.Turn(message="Find channel depths and wave heights", mode="ask"), [], model
    )
    groups = reply.evidence_groups
    assert reply.retrieval.selected == ["0", "1"]
    assert groups.leads[0].preview == "/preview/0"
    assert groups.leads[0].excerpt == "Observation 0"
    assert "Observation 0" not in reply.answer
    if answer_mode == "only_leads":
        assert [s.id for s in groups.leads] == ["0", "1"]
        assert not groups.recommendations and not reply.citations
        assert model.generate.await_count == 1 and reply.supported_count == 0
        assert "leads" in reply.answer and reply.research.references == ["0", "1"]
        return
    assert [s.id for s in groups.leads] == ["0"]
    assert [s.id for s in groups.recommendations] == ["1"]
    assert [c.id for c in reply.citations] == ["1"] and reply.supported_count == 1
    context = model.generate.await_args.args[1]
    assert list(context["records"]) == context["thumbnail_ids"] == ["1"]
    assert context["searches"][0]["sources"] == context["searches"][0]["evidence"] == []
    assert context["searches"][1]["sources"] == ["1"]
    assert reply.steps[0].sources == ["0", "1"]
    assert reply.research.references == ["1", "0"]


def test_followup_resolves_lead_positions_without_changing_citations():
    item = service.Exchange(
        question="Which?",
        answer="One match",
        citation_ids=["a"],
        recommendation_ids=["a", "b"],
        lead_ids=["c", "d"],
    )
    assert inspection.resolve([item], route(positions=[3])) == (item, ["c"])
    assert inspection.resolve([item], route(positions=[5])) == (item, [])
    assert item.citation_ids == ["a"]
    leads = service.Exchange(question="More?", answer="Leads", lead_ids=["d"])
    assert inspection.resolve([leads], route(positions=[1])) == (leads, ["d"])


def test_tier_scores_keep_partial_hits_and_count_switches_once():
    from scripts.benchmark_hybrid import compare_tiers

    def run(fit):
        return [
            dict(
                project="P",
                reviewed=["a", "b", "c"],
                selected=["a", "b"],
                direct=["a"] if fit == "supported" else [],
                assessments=[
                    dict(id="a", target=1, fit=fit),
                    dict(id="b", target=1, fit="partial"),
                    dict(id="c", target=1, fit="unchecked"),
                ],
            )
        ]

    labels = [dict(project="P", records=[dict(id="a", grade=2)])]
    report = compare_tiers([run("supported"), run("partial")], [dict(project="P")], labels)
    assert report["tier_agreement"] == pytest.approx(2 / 3)
    assert report["transitions"]["recommendation to lead"] == 1
    assert report["combined"]["record_agreement"] == 1
    assert report["combined"]["stable_projects"] == ["P"]
    assert report["recommendations"]["before"]["precision"] == 1
    assert report["recommendations"]["after"]["precision"] is None
    assert report["leads"]["before"]["unjudged"] == 1
    assert report["leads"]["after"]["useful"] == 1
    assert report["leads"]["stable_projects"] == []
