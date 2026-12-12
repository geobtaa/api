from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.elasticsearch import search
from app.services.extent import facets
from app.services.extent.classifier import VERSION


def params(**kwargs):
    return search.SearchParams(index_name="catalog", **kwargs)


def test_extent_or_does_not_change_other_facets():
    assert search._build_exact_filter_clauses(
        "geo_extent", ["statewide", "county_wide"], "and"
    ) == [{"terms": {"geo_extent": ["statewide", "county_wide"]}}]
    assert search._build_exact_filter_clauses("geo_extent_state", ["pa", "oh"], "and") == [
        {"terms": {"geo_extent_state": ["pa", "oh"]}}
    ]
    assert len(search._build_exact_filter_clauses("dct_spatial_sm", ["PA", "OH"], "and")) == 2


def test_disjunctive_aggregation_preserves_sibling_filters_and_exclusions():
    p = params(
        include_filters={
            "geo_extent": ["statewide"],
            "geo_extent_state": ["pa"],
            "gbl_resourceClass_sm": ["Maps"],
        },
        exclude_filters={"geo_extent": ["unknown"]},
        include_filter_operator="and",
    )
    selection = search.SearchFacetSelection(
        {"geo_extent": facets.aggregation("geo_extent")}, ("geo_extent",)
    )
    plan = search.SearchQueryBuilder(p, p.criteria(), selection).build()
    executor = search.SearchExecutor(p, plan, selection)
    assert executor._fallback_kwargs()["aggs"] == plan.search_query["aggs"]
    scope = plan.search_query["aggs"]["geo_extent"]["aggs"]["scope"]["filter"]["bool"]
    assert {"terms": {"geo_extent": ["statewide"]}} in plan.bool_query["filter"]
    assert {"terms": {"geo_extent": ["statewide"]}} not in scope["filter"]
    assert {"terms": {"geo_extent_state": ["pa"]}} in scope["filter"]
    assert {"terms": {"geo_extent": ["unknown"]}} in scope["must_not"]
    assert {"term": {"gbl_resourceClass_sm.keyword": "Maps"}} in scope["filter"]
    assert search.public_visibility_filter_clauses()[0] in scope["filter"]


@pytest.mark.asyncio
async def test_hidden_until_complete_and_filters_fail_closed():
    es = MagicMock()
    es.indices.get_mapping = AsyncMock(return_value={"catalog": {"mappings": {"_meta": {}}}})
    assert (await facets.readiness(es, "alias"))[1] is False
    with pytest.raises(HTTPException) as error:
        await facets.readiness(es, "alias", {"geo_extent": ["statewide"]})
    assert error.value.status_code == 503
    es.indices.get_mapping.return_value["catalog"]["mappings"]["_meta"].update(
        extent_ready=True,
        extent_classifier_version=VERSION,
        extent_state_labels={"pa": "Pennsylvania"},
    )
    name, ready, _, labels = await facets.readiness(es, "alias")
    assert name == "catalog" and ready and labels["pa"] == "Pennsylvania"


@pytest.mark.asyncio
async def test_flattening_and_separate_state_labels(monkeypatch):
    monkeypatch.setattr(search, "_store_cached_search_aggregations", AsyncMock())
    response = {"aggregations": {"geo_extent_state": {"scope": {"values": {"buckets": []}}}}}
    selection = search.SearchFacetSelection(
        {"geo_extent_state": {}}, ("geo_extent_state",), extent_state_labels={"pa": "Pennsylvania"}
    )
    await search.FacetService().apply_to_response(response, selection)
    assert response["aggregations"]["geo_extent_state"] == {
        "buckets": [],
        "labels": {"pa": "Pennsylvania"},
    }


def test_state_autocomplete_uses_name_not_id():
    bucket = {
        "key": "division-uuid",
        "doc_count": 12,
        "display": {
            "hits": {
                "hits": [
                    {
                        "_source": {
                            "geo_extent_state_labels": [
                                {"id": "division-uuid", "name": "Pennsylvania"}
                            ]
                        }
                    }
                ]
            }
        },
    }
    result = search.process_facet_response([bucket], "geo_extent_state", {}, q_facet="penn")
    assert result["data"][0]["attributes"] == {
        "value": "division-uuid",
        "hits": 12,
        "label": "Pennsylvania",
    }
