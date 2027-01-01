from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.conversation import assessment, hybrid, provider, research
from app.services.conversation import scope_review as scope


def target(year, area="Harbor", role="observation"):
    return research.Step(
        topic=f"Wharf inventory around {year}",
        time_role=role,
        tried=["wharves"],
        count=1,
        probes=[
            research.Probe(
                operation="initial",
                term="wharves",
                hits=1,
                candidates=1,
                area=area,
                years=["", ""],
                filters=[],
            )
        ],
    )


ROW = dict(
    dct_accessRights_s="Public",
    dct_title_s="Wharf inventory",
    dct_spatial_sm="Harbor",
    dct_temporal_sm="1983",
    dct_issued_s="2015",
)
FIELDS = {i: k for i, k in enumerate(scope.FIELDS, 1) if k in ROW}


def found(**kwargs):
    return scope.Finding(
        **(
            dict(
                record=1,
                place="covers",
                where=2,
                time="covers",
                when=3,
                role="observation",
                evidence="Harbor 1983",
            )
            | kwargs
        )
    )


def accepted():
    return assessment.outcome(
        "a", ROW, "supported", "none", field="dct_title_s", quote=ROW["dct_title_s"]
    )


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        ("1975; 1990", False),
        ("1975, 1983-01-15", True),
        ("1981–1983", True),
        ("1976/1980 | 1990 to 1995", False),
        ("1970; uncertain", None),
        ("1983-02-29", None),
        ("1995–1974", None),
        ("", None),
    ],
)
def test_separate_periods_are_not_one_continuous_range(dates, expected):
    step = target(1983)
    step.probes[0].years = ["1983", "1984"]
    row = dict(ROW, dct_temporal_sm=dates)
    match = scope.time_match(step, row)
    assert (match[2] if match else None) is expected


def test_conflicts_must_match_date_role_and_original_probe():
    step = target(2015, role="publication")
    step.probes[0].years = ["2015", ""]
    assert scope.time_match(step, ROW)[2]
    step.time_role = "observation"
    assert not scope.time_match(step, ROW)[2]
    step.time_role = "event"
    assert scope.time_match(step, ROW) is None
    step.time_role = "publication"
    step.probes[0].operation = "expanded"
    assert scope.time_match(step, ROW) is None


def test_like_for_like_snapshots_only():
    steps = [target(1983), target(2015), target(1992, "Upland"), target(1999, role="publication")]
    steps.append(target(1974).model_copy(update=dict(topic="Wharf inventory before 1974")))
    comparisons = scope.snapshots(steps)
    assert comparisons == {0: (1983, {2015}), 1: (2015, {1983})}
    assert scope.other_snapshot(steps[0], ROW, comparisons[0]) is None
    assert scope.other_snapshot(steps[1], ROW, comparisons[1]) == "dct_temporal_sm"
    series = dict(ROW, dct_temporal_sm="1970-2022")
    assert scope.other_snapshot(steps[1], series, comparisons[1]) is None


@pytest.mark.parametrize(
    ("params", "fit", "reason"),
    [
        (dict(place="disjoint"), "partial", "place"),
        (dict(place="disjoint", where=3), "partial", "place"),
        (dict(place="regional"), "partial", "place"),
        (dict(place="subset"), "partial", "place"),
        (dict(time="disjoint"), "partial", "vintage"),
        (dict(time="disjoint", when=4), "partial", "vintage"),
        (dict(time="disjoint", role="publication", when=4), "partial", "vintage"),
        (dict(time="disjoint", when=90), "partial", "vintage"),
        (dict(time="unknown"), "partial", "vintage"),
        (dict(), "supported", "none"),
    ],
)
def test_scope_citations_and_partial_use(params, fit, reason):
    a = scope.apply(accepted(), ROW, target(2009), FIELDS, found(**params))
    assert (a.fit, a.reason) == (fit, reason)
    assert a.excerpt == ROW[a.field]
    if fit == "partial":
        assert a.limitation == reason and a.field == "dct_title_s"


async def run(steps, model, rows=None):
    if rows is None:
        rows = [("a", ROW)]
    groups = [{i: accepted() for i in range(len(steps))} for _ in rows]
    await scope.verify(
        model, "Study", [hybrid.target(i, s) for i, s in enumerate(steps)], steps, rows, groups
    )
    return groups


def model(*responses, room=2):
    return SimpleNamespace(
        generate=AsyncMock(side_effect=list(responses)),
        record_calls=0,
        calls=provider.MAX_GENERAL_CALLS - room - 1,
    )


@pytest.mark.asyncio
async def test_no_spare_call_still_enforces_only_the_observation_snapshot():
    m = model(room=0)
    (group,) = await run([target(1983), target(2015)], m)
    assert group[0].fit == "supported" and group[1].reason == "date_conflict"
    m.generate.assert_not_called()


@pytest.mark.asyncio
async def test_ambiguous_or_unknown_record_numbers_leave_baseline_intact():
    bad = found(place="disjoint")
    m = model(scope.Review(findings=[bad, bad, found(record=99)]))
    (group,) = await run([target(1983)], m)
    assert group[0] == accepted()


@pytest.mark.asyncio
async def test_isolation_and_answer_reservation():
    m = model(scope.Review(findings=[found(place="disjoint")]), room=1)
    groups = await run(
        [target(1983), target(1983, "Cove")],
        m,
        rows=[("a", ROW), ("b", dict(ROW, dct_accessRights_s="Restricted"))],
    )
    m.generate.assert_awaited_once()
    context = m.generate.await_args.args[1]
    assert set(context["records"]) == {1} and context["need"]["area"] == "Harbor"
    assert groups[0][0].fit == "partial" and groups[0][1].fit == "supported"


@pytest.mark.asyncio
async def test_scope_failure_preserves_decisions_and_budget_errors_propagate():
    (group,) = await run([target(1983)], model(provider.Unavailable()))
    assert group[0] == accepted()
    with pytest.raises(provider.BudgetExceeded):
        await run([target(1983)], model(provider.BudgetExceeded()))


@pytest.mark.parametrize(
    ("issued", "coverage", "exclude"),
    [
        ("1977", "1976", True),
        ("1977", "1988", False),
        ("1985", "1985", False),
        ("1975", "1970-2005", False),
        ("1975", "1975; 1996", False),
        ("1975", "1995", False),
        ("1975", "", True),
        ("1977", "", False),
    ],
)
def test_comparison_keeps_ties_reissues_and_ambiguous_series(issued, coverage, exclude):
    step = target(1995, role="publication")
    row = dict(ROW, dct_temporal_sm=coverage, dct_issued_s=issued)
    assert bool(scope.other_snapshot(step, row, (1995, {1975}))) is exclude


@pytest.mark.asyncio
async def test_separate_targets_keep_their_own_geography():
    m = model(scope.Review(findings=[found()]), scope.Review(findings=[found(place="disjoint")]))
    (group,) = await run([target(1983), target(1983, "Cove")], m)
    assert [c.args[1]["need"]["area"] for c in m.generate.await_args_list] == ["Harbor", "Cove"]
    assert group[0].fit == "supported" and group[1].reason == "place_conflict"


def test_index_or_issue_year_cannot_contradict_observation_overlap():
    step = target(1983)
    step.probes[0].years = ["1980", "1988"]
    a = scope.apply(accepted(), ROW, step, FIELDS, found(time="disjoint", when=3))
    assert a.fit == "partial"
    row = dict(ROW, gbl_indexYear_im="2019", dct_temporal_sm="")
    assert scope.time_match(step, row) is None


def test_parent_area_alone_cannot_prove_a_place_conflict():
    step = target(1983, "Port, Region")
    assert not scope.place_conflict(step, dict(ROW, dct_spatial_sm="Region"), "dct_spatial_sm")
    assert not scope.place_conflict(
        step, dict(ROW, dct_spatial_sm="Port, Region"), "dct_spatial_sm"
    )
    assert scope.place_conflict(step, dict(ROW, dct_spatial_sm="Upland, Region"), "dct_spatial_sm")


def test_scope_warnings_keep_existing_limitations_and_reach_answer():
    step = target(1983)
    old = assessment.outcome("a", ROW, "partial", "measure")
    item = scope.apply(old, ROW, step, FIELDS, found(place="regional", time="unknown"))
    assert item.reason == "measure" and item.detail.startswith(old.detail)
    step.assessments = [item]
    evidence = assessment.verified_evidence(step)[0]
    assert assessment.REASONS["place"] in evidence["caution"]
    assert assessment.REASONS["vintage"] in evidence["caution"]
