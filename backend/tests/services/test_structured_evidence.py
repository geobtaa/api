"""Test extraction and evidence decisions with synthetic records only."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.conversation import assessment, provider, research, structured


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("CONVERSATION_MODEL_DIR", raising=False)
    monkeypatch.setenv("CONVERSATION_STRUCTURED_EVIDENCE", "true")
    structured.encode.cache_clear()


def step(subject="Reservoir depth", area="Oregon, United States", role="unspecified", years=None):
    return research.Step(
        topic=subject,
        tried=[subject],
        count=0,
        time_role=role,
        probes=[
            research.Probe(
                operation="initial",
                term=subject,
                hits=1,
                candidates=1,
                area=area,
                years=years or ["", ""],
                filters=[],
            )
        ],
    )


def sample(**extra):
    return dict(
        dict(
            dct_title_s="Reservoir depth",
            dct_accessRights_s="Public",
            dct_spatial_sm="Oregon",
            dct_description_sm="Recorded dissolved oxygen in mg/L.",
        ),
        **extra,
    )


def proposal(passages, kind="variable", value="dissolved oxygen", field="dct_description_sm"):
    i = next(i for i, p in passages.items() if p[0] == field)
    return structured.Span(kind=kind, value=value, passage=i)


def verify(row, need, output=None):
    packets = structured.packet(row)
    facts = structured.assemble(packets, output or structured.Extraction(facts=[]))
    return structured.evaluate("r", row, need, facts)


def test_extraction_binds_type_and_exact_citation():
    passages = structured.packet(sample(dct_issued_s="2010"))
    valid = proposal(passages)
    facts = structured.validated(
        passages,
        structured.Extraction(
            facts=[
                valid,
                valid,
                proposal(passages, value="sugar"),
                proposal(passages, value="solved"),
                proposal(passages, kind="attribute", value="Reservoir", field="dct_title_s"),
                proposal(passages, value="2010", field="dct_issued_s"),
                valid.model_copy(update={"passage": 999}),
            ]
        ),
    )
    assert len(facts) == 1 and facts[0].value == "dissolved oxygen"
    assert facts[0].origin == "extraction" and facts[0].excerpt == sample()["dct_description_sm"]
    changed = structured.packet(sample(dct_description_sm="Recorded temperatures."))
    assert not structured.validated(changed, structured.Extraction(facts=[valid]))


def test_packet_identity_ignores_scope_but_tracks_the_public_snapshot():
    row = sample()
    p = structured.packet(row)
    other = dict(reversed(list(row.items()))) | {
        "coverage_note": "Regional",
        "ocr · x": "untrusted",
        "internal": "ignore",
        "gbl_indexYear_im": "1980",
    }
    assert p == structured.packet(other)
    assert structured.key("x", p) != structured.key(
        "x", structured.packet(sample(dct_issued_s="1980"))
    )
    assert structured.key("y", p) != structured.key("x", p)
    restricted = sample(**{"field · TEMP (1)": "Temperature", "dct_accessRights_s": "Restricted"})
    assert all("TEMP" not in f for f, t in structured.packet(restricted).values())


def test_location_requires_state_but_not_redundant_country():
    assert verify(sample(), step()).fit == "supported"
    assert verify(sample(), step(area="Cedar, Oregon")).reason == "place"
    assert verify(sample(coverage_note="Regional"), step()).fit == "partial"
    assert verify(sample(dct_spatial_sm="West Virginia"), step(area="Virginia")).fit == "rejected"
    assert verify(sample(dct_accessRights_s="Restricted"), step()).reason == "access"


@pytest.mark.parametrize(
    "role,expected",
    [("publication", "date_conflict"), ("observation", "none"), ("attribute", "vintage")],
)
def test_date_roles(role, expected):
    check = verify(
        sample(dct_issued_s="2001", dct_temporal_sm="1985"), step(role=role, years=["1980", "1990"])
    )
    assert check.reason == expected


def test_measures_and_negative_evidence():
    row = sample()
    output = structured.Extraction(facts=[proposal(structured.packet(row))])
    need = step("dissolved oxygen")
    assert verify(row, need).fit == "rejected"
    check = verify(row, need, output)
    assert check.fit == "supported" and check.field == "dct_description_sm"
    assert (
        verify(sample(dct_description_sm="Does not contain dissolved oxygen."), need, output).fit
        == "rejected"
    )
    assert verify(row, step("Reservoir depth field")).reason == "measure"
    assert verify(row, step("Reservoir depth polygons")).reason == "geometry"


def test_paraphrase_can_only_support_a_partial_input(monkeypatch):
    monkeypatch.setattr(structured, "similarity", lambda items, *args: [0.9] * len(items))
    check = verify(sample(), step("Water sounding"))
    assert check.fit == "partial" and check.semantic and check.material in check.excerpt


@pytest.mark.asyncio
async def test_cache_reuses_facts_without_storing_a_question_or_verdict(monkeypatch):
    storage = {}

    class Cache:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, k):
            return storage.get(k)

        async def set(self, k, value, ex):
            assert ex > 0
            storage[k] = value

    monkeypatch.setattr(structured.sets, "client", Cache)
    row = sample()
    output = structured.Extraction(facts=[proposal(structured.packet(row))])
    model = SimpleNamespace(generate=AsyncMock(return_value=output))
    for need, fit in [
        (step("dissolved oxygen"), "supported"),
        (step("Snowfall measurements"), "missing"),
    ]:
        r = research.Results(["r"], 1, {"r": row}, 1, 1, {}, [], [], "", [], [])
        await assessment.assess(model, "private question", research.State(), [need], r)
        assert need.fit == fit
    assert model.generate.await_count == 1
    assert "private question" not in str(model.generate.await_args)
    assert "Snowfall" not in str(storage) and "supported" not in str(storage)
    assert model.generate.await_args.kwargs["record_review"]


@pytest.mark.asyncio
async def test_one_packet_multiple_eligible_needs_and_budget():
    row = sample()
    r = research.Results(
        ["r"], 1, {"r": row}, 1, 1, {}, [], [], "", [], [], candidates=[["r"], [], ["r"]]
    )
    load = AsyncMock(return_value=structured.Extraction(facts=[]))
    steps = [step(), step(), step("Precipitation totals")]
    (group,) = await structured.review(None, steps, r, loader=load)
    assert list(group) == [0, 2] and group[0].fit == "supported" and group[2].fit == "rejected"
    load.assert_awaited_once()
    load.side_effect = provider.BudgetExceeded()
    with pytest.raises(provider.BudgetExceeded):
        await structured.review(None, steps, r, loader=load)
    load.side_effect = asyncio.TimeoutError
    (group,) = await structured.review(None, steps, r, loader=load)
    assert group[0].fit == "unchecked" and group[0].reason == "timeout"
