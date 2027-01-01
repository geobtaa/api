from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.services.conversation import catalog, geography, investigation, provider, research, service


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


def blueprint(**updates):
    data = plan(intent="search", needs=[target()], subject_changed=True).model_dump()
    return investigation.Blueprint(
        **(data | dict(areas=[], time_role="unspecified", preferred=[]) | updates)
    )


def test_manual_date_edits_supersede_stale_targets():
    current = research.state(
        [("q", "beaches"), (catalog.YEAR + "[start]", "1970")],
        needs=[target(first=1970, last=1980), target(first=1990, last=2000)],
    )
    next_plan = investigation.prepare(
        blueprint(intent="adjust", subject_changed=False, needs=[]),
        current,
        [("q", "beaches")],
        "Continue",
    )
    assert len(next_plan.needs) == 2 and all(n.first is n.last is None for n in next_plan.needs)
    assert not investigation.prepare(
        blueprint(intent="adjust", subject_changed=False, needs=[]),
        current,
        [("q", "forests")],
        "Continue",
    ).needs


def test_forged_state_cannot_supply_boolean_or_excessive_retries():
    term = dict(term="caves", first=None, last=None)
    for bad in [dict(term, term="caves OR beaches"), dict(term, retries=["word"] * 8)]:
        with pytest.raises(ValidationError):
            research.State(needs=[bad])


@pytest.mark.asyncio
async def test_unscoped_discovery_is_blocked(monkeypatch):
    model = provider.Provider()
    model.generate = AsyncMock(return_value=blueprint(needs=[]))
    lookup = AsyncMock()
    monkeypatch.setattr(catalog, "search_ids", lookup)
    turn = service.Turn(message="What about the other one?", mode="ask")
    assert (await service.respond(turn, [], model)).status == "clarify"
    lookup.assert_not_awaited()


def test_area_context_does_not_survive_explicit_manual_change():
    a = research.Area(name="Pebble Bay", parent="California", kind="feature")
    prior = research.state([("q", "shoreline"), (catalog.SPATIAL, "California")], areas=[a])
    p = blueprint(intent="adjust", subject_changed=False, needs=[])
    resolved = investigation.prepare(
        p, prior, [("q", "shoreline"), (catalog.SPATIAL, "Oregon")], "Try again"
    )
    assert not resolved.areas


def test_geographic_qualification_and_nested_states():
    a = research.Area(name="Richmond", parent="Virginia", kind="settlement")
    rows = {
        "a": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "West Virginia"},
        "b": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "California"},
        "c": {"dct_title_s": "Richmond contours", "dct_spatial_sm": "Virginia"},
        "d": {"dct_title_s": "Statewide contours of Virginia"},
    }
    area = geography.region([("geo_label", a.name + ", " + a.parent)])
    assert [geography.coverage(r, area) for r in rows.values()] == [None, None, "local", "regional"]
    assert geography.state_match("West Virginia and Virginia", "Virginia")
    assert not geography.state_match("West Virginia", "Virginia")


def test_clean_terms():
    assert (
        research.clean("harbor charts", "Try charts without requiring the word harbor") == "charts"
    )
    assert research.clean("housing share 25%", "") == "housing share"
