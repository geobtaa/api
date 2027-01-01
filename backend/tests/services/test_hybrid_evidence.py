"""Hybrid decisions with synthetic records. No remote requests."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.conversation import assessment, hybrid, provider, research, structured
from scripts.benchmark_hybrid import RecordedModel

ROW = dict(
    dct_title_s="Cedar harbor moorings",
    dct_accessRights_s="Public",
    dct_spatial_sm="Cedar",
    dct_description_sm="Harbor moorings represented by points.",
)
GOAL = "Compare harbor moorings. Boat slips are acceptable."


def need():
    return research.Step(
        topic="harbor moorings",
        tried=["moorings"],
        count=0,
        probes=[
            research.Probe(
                operation="initial",
                term="moorings",
                area="Cedar",
                filters=[],
                years=["", ""],
                hits=1,
                candidates=1,
            )
        ],
    )


def requirement(**fields):
    return hybrid.Requirement(
        **(
            dict(
                target=1,
                indispensable=["harbor moorings"],
                alternatives=["Boat slips"],
                attribute=None,
                geometry="any",
            )
            | fields
        )
    )


def outcome(**fields):
    number = next(i for i, (f, _) in structured.packet(ROW).items() if f == "dct_description_sm")
    return hybrid.Verdict(
        **(
            dict(
                target=1,
                fit="supported",
                reason="none",
                passage=number,
                material="Harbor moorings",
                use="Compare harbor moorings across districts.",
            )
            | fields
        )
    )


def data():
    return research.Results(["r"], 1, {"r": ROW}, 1, 1, {}, [], [], "", [], [])


def model(*responses):
    return SimpleNamespace(generate=AsyncMock(side_effect=list(responses)), calls=0, record_calls=0)


def test_requirement_validation_preserves_scope_and_discards_invented_terms():
    req = requirement(
        indispensable=["moorings", "invented"],
        alternatives=["unrequested", "Boat slips"],
        attribute="PORT_ID",
        geometry="polygon",
    )
    scoped = hybrid.bind(GOAL, [need()], hybrid.Requirements(needs=[req]))[0]
    assert scoped["area"] == "Cedar" and scoped["geometry"] == "any"
    assert scoped["attribute"] is None and scoped["indispensable"] == ["moorings"]
    assert scoped["alternatives"] == ["Boat slips"]
    duplicate = hybrid.bind(GOAL, [need()], hybrid.Requirements(needs=[req, req]))[0]
    assert duplicate == hybrid.target(0, need())


@pytest.mark.asyncio
async def test_assess_uses_saved_facts_and_skips_extraction(monkeypatch):
    monkeypatch.setenv("CONVERSATION_HYBRID_EVIDENCE", "true")
    monkeypatch.setenv("CONVERSATION_STRUCTURED_EVIDENCE", "true")
    parsed = hybrid.Requirements(needs=[requirement()])
    decision = outcome()
    m = model(parsed, hybrid.Review(decisions=[decision]))
    saved = structured.Extraction(
        facts=[structured.Span(kind="geometry", passage=decision.passage, value="points")]
    )
    cache = AsyncMock(return_value=saved)
    monkeypatch.setattr(structured, "cached_extract", cache)
    s, r = need(), data()
    await assessment.assess(m, GOAL, research.State(), [s], r)
    assert cache.await_args.kwargs == {"read_only": True}
    assert m.generate.await_count == 2
    first, second = m.generate.await_args_list
    assert "passages" not in first.args[1] and second.kwargs["record_review"]
    assert second.args[1]["facts"] == [("geometry", decision.passage, "points")]
    assert s.accepted_alternatives == ["Boat slips"] and s.indispensable == ["harbor moorings"]
    assert s.fit == "supported" and r.direct == ["r"]
    assert (
        s.assessments[0].use == decision.use
        and s.assessments[0].material in s.assessments[0].excerpt
    )


@pytest.mark.asyncio
async def test_cold_cache_does_not_pay_for_a_second_record_call(monkeypatch):
    cache = AsyncMock()
    cache.get.return_value = None
    cache.__aenter__.return_value = cache
    monkeypatch.setattr(structured.sets, "client", lambda: cache)
    m = model()
    empty = await structured.cached_extract(m, "x", structured.packet(ROW), read_only=True)
    assert empty.facts == []
    m.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hard_conflict_does_not_drop_an_unrelated_need():
    s, t = need(), need()
    s.time_role = "publication"
    s.probes[0].years = ["1990", "2000"]
    steps = [s, t]
    bound = hybrid.bind(GOAL, steps, hybrid.Requirements(needs=[]))
    m = model(hybrid.Review(decisions=[outcome(target=2)]))
    results = await hybrid.record(
        m,
        GOAL,
        "r",
        ROW | {"dct_issued_s": "2020"},
        steps,
        bound,
        [0, 1],
        structured.Extraction(facts=[]),
    )
    assert results[0].reason == "date_conflict" and results[1].fit == "supported"
    assert [t["target"] for t in m.generate.await_args.args[1]["targets"]] == [2]


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"area": "Oregon"}, "place"),
        ({"attribute": "code"}, "measure"),
        ({"geometry": "polygon"}, "geometry"),
    ],
)
def test_missing_fact_caps_a_positive_without_overriding_rejections(changes, reason):
    s = need()
    req = hybrid.target(0, s) | changes
    passages = structured.packet(ROW)
    gap, conflict = hybrid.constraints(ROW, s, req, [])
    assert (gap, conflict) == (reason, None)
    check = hybrid.validate("x", ROW, req, passages, [outcome()], gap)
    assert check.fit == "partial" and check.reason == reason
    no = outcome(fit="rejected", reason="background")
    assert hybrid.validate("x", ROW, req, passages, [no], gap).fit == "rejected"


@pytest.mark.parametrize(
    "invalid",
    [
        dict(material="invented"),
        dict(use="Visit https://example.org for details"),
        dict(passage=1234),
    ],
)
def test_invalid_support_is_never_selected(invalid):
    result = hybrid.validate(
        "x", ROW, hybrid.target(0, need()), structured.packet(ROW), [outcome(**invalid)], "none"
    )
    assert result.fit == "unchecked" and not result.use


@pytest.mark.asyncio
async def test_retry_is_limited_to_invalid_targets_and_reserves_final_call():
    s, t = need(), need()
    m = model(
        hybrid.Requirements(needs=[]),
        hybrid.Review(decisions=[outcome(), outcome(target=2, passage=999)]),
        hybrid.Review(decisions=[outcome(target=2)]),
    )
    load = AsyncMock(return_value=structured.Extraction(facts=[]))
    (result,) = await hybrid.review(m, GOAL, [s, t], data(), loader=load)
    assert result[1].rechecked_from == "invalid_passage" and not result[0].rechecked_from
    assert [t["target"] for t in m.generate.await_args.args[1]["targets"]] == [2]
    load.assert_awaited_once()
    m = model(hybrid.Review(decisions=[]))
    m.calls = provider.MAX_GENERAL_CALLS - 1
    await hybrid.review(m, GOAL, [s], data(), loader=load)
    assert m.generate.await_count == 1 and m.generate.await_args.kwargs["record_review"]


@pytest.mark.asyncio
async def test_budget_errors_propagate_and_changed_replays_fail():
    with pytest.raises(provider.BudgetExceeded):
        await hybrid.requirements(model(provider.BudgetExceeded()), GOAL, [need()])
    with pytest.raises(provider.BudgetExceeded):
        await hybrid.review(
            model(hybrid.Requirements(needs=[]), provider.BudgetExceeded()),
            GOAL,
            [need()],
            data(),
            loader=AsyncMock(return_value=structured.Extraction(facts=[])),
        )
    capture = RecordedModel([])
    await hybrid.requirements(capture, GOAL, [need()])
    with pytest.raises(ValueError, match="manifest"):
        capture.verify()
