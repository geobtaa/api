"""Validate patron search parameters and read public catalog records."""

import json
import re
from typing import Literal
from urllib.parse import parse_qsl, urlencode

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.api.v1.advanced_search_utils import validate_adv_q
from app.elasticsearch.search import (
    SearchFacetSelection,
    SearchParams,
    SearchQueryBuilder,
)
from app.services.search_service import SearchService
from db.models import resources
from db.session import async_session

Pairs = list[tuple[str, str]]
GEO = "include_filters[geo]"
YEAR = "include_filters[year_range]"
CLASS = "gbl_resourceClass_sm"
SPATIAL = "include_filters[dct_spatial_sm][]"
CLASS_KEY = f"include_filters[{CLASS}][]"
QUESTION = re.compile(
    r"^(?:what|who|which|where|how|can|could|when|why|are there|do you|show me|find me|"
    r"i need|i want|i['’]m|i am|help me)\b",
    re.I,
)
LITERAL = re.compile(r'["“”]|(?:^|\s)(?:AND|OR|NOT)\b|^\S+:\S+|^10\.\d+/|^https?://')


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discover", "refine", "clarify", "compare", "discuss_previews", "guidance"]
    keywords: str | None
    alternatives: list[str]
    broader_topic: str | None
    feature_name: str | None
    visual_style: str | None
    visual_query: str | None
    place: str | None
    relation: Literal["within", "intersects"] | None
    start: int | None
    end: int | None
    resource_class: Literal["Maps", "Datasets", "Imagery", "Websites", "Collections"] | None
    access: Literal["Public", "Restricted"] | None
    file_format: Literal["Shapefile", "GeoTIFF", "GeoJSON", "CSV", "PDF", "JPEG", "TIFF"] | None
    remove: list[Literal["place", "years", "class", "access", "format"]]
    clarification: Literal["location", "period", "subject"] | None


def parse_context(raw: str) -> Pairs:
    pairs = parse_qsl(raw, keep_blank_values=True, max_num_fields=150)
    for key, value in pairs:
        if "import_id" in key.lower() or key == "include_non_public":
            raise HTTPException(422, "Only public catalog searches support conversation.")
        if key not in {
            "q",
            "search_field",
            "adv_q",
            "sort",
            "view",
            "geo_label",
            "ogm_repo[]",
            "include_filter_operator",
        } and not re.fullmatch(
            r"(?:fq|include_filters|exclude_filters)\[[\w.]+\](?:\[[\w]*\])*", key
        ):
            raise HTTPException(422, "Unsupported search parameter.")
        if key == "adv_q":
            validate_adv_q(json.loads(value))
    return pairs


def literal(message: str, pairs: Pairs) -> bool:
    # Check each identifier property separately so separators cannot cause backtracking.
    identifier = (
        not any(c.isspace() for c in message)
        and any(c.isdecimal() for c in message)
        and any(c in "-_/" for c in message)
    )
    return bool(
        identifier
        or LITERAL.search(message)
        or any(k == "adv_q" or (k == "search_field" and v != "all_fields") for k, v in pairs)
    )


def simple_keywords(value: str) -> str:
    q = " ".join(value.split())
    if len(q) > 220 or re.search(r"[^\w\s.,’'-]|\b(?:AND|OR|NOT)\b", q):
        raise ValueError("Expected simple keywords")
    return q


def arguments(pairs: Pairs) -> dict:
    search = SearchService()
    params = dict(pairs)
    encoded = urlencode(list(dict.fromkeys(pairs)))
    includes, excludes = search.extract_new_style_filters(encoded)
    return dict(
        fq=search.extract_filter_queries(encoded),
        include_filters=includes,
        exclude_filters=excludes,
        include_filter_operator="or" if params.get("include_filter_operator") == "or" else "and",
        adv_q=validate_adv_q(json.loads(params["adv_q"])) if "adv_q" in params else None,
    )


async def eligible_ids(pairs: Pairs, ids: list[str]) -> list[str]:
    """Recheck public visibility and patron filters without rescoring the IDs."""
    if not ids:
        return []
    service = SearchService()
    params = SearchParams(
        query=None,
        index_name=service.index_name,
        **arguments(pairs),
    )
    plan = SearchQueryBuilder(params, params.criteria(), SearchFacetSelection({}, ())).build()
    response = await service.es.search(
        index=service.index_name,
        body={
            "query": {"bool": {"filter": [plan.search_query["query"], {"terms": {"id": ids}}]}},
            "size": len(ids),
            "_source": ["id"],
        },
    )
    found = {hit["_source"]["id"] for hit in response["hits"]["hits"]}
    return [rid for rid in ids if rid in found]


async def search_ids(pairs: Pairs, limit: int = 8) -> tuple[list[str], int]:
    criteria = arguments(pairs)
    params = dict(pairs)
    result = await SearchService().search(
        q=params.get("q"),
        limit=limit,
        sort=params.get("sort"),
        facets="none",
        hydrate_hits=False,
        fq_direct=criteria.pop("fq"),
        **criteria,
    )
    if "error" in result:
        raise RuntimeError("Search unavailable")
    return [row["id"] for row in result["data"]], result["meta"]["pages"]["total_count"]


def public_rows():
    # Both legacy and integrated schemas are supported. Some only have deleted_at
    # in PostgreSQL and not in the local SQLAlchemy table definition.
    return (
        resources.c.publication_state == "published",
        resources.c.gbl_suppressed_b.is_not(True),
        func.to_jsonb(resources.table_valued()).op("->>")("deleted_at").is_(None),
    )


RECORD_FIELDS = (
    "dct_title_s",
    "dct_description_sm",
    "dct_issued_s",
    "dct_temporal_sm",
    "gbl_indexYear_im",
    "dct_spatial_sm",
)


async def evidence(ids: list[str]) -> dict[str, dict[str, str]]:
    stmt = select(resources.c.id, *(resources.c[key] for key in RECORD_FIELDS)).where(
        resources.c.id.in_(ids), *public_rows()
    )
    async with async_session() as session:
        rows = (await session.execute(stmt)).mappings().all()
    result = {}
    for row in rows:
        fields = {}
        for key in RECORD_FIELDS:
            value = row[key]
            if value:
                fields[key] = (
                    ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                )[:500]
        if fields.get("dct_title_s"):
            result[row["id"]] = fields
    return {rid: result[rid] for rid in ids if rid in result}
