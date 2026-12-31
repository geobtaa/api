"""Translate constrained model proposals into the Geoportal's existing search filters."""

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
    prepare_matching,
)
from app.services.nominatim_service import build_nominatim_search_response
from app.services.search_service import SearchService
from db.models import resources
from db.session import async_session

Pairs = list[tuple[str, str]]
GEO = "include_filters[geo]"
YEAR = "include_filters[year_range]"
CLASS = "gbl_resourceClass_sm"
ACCESS = "dct_accessRights_s"
FORMAT = "dct_format_s.keyword"
QUESTION = re.compile(
    r"^(?:what|who|which|where|how|can|could|when|why|are there|do you|show me|find me|"
    r"i need|i want|i['’]m|i am|help me)\b",
    re.I,
)
LITERAL = re.compile(
    r'["“”]|(?:^|\s)(?:AND|OR|NOT)\b|^\S+:\S+|^(?=\S*\d)\S*[-_/]\S*$|^10\.\d+/|^https?://'
)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discover", "refine", "clarify", "compare", "discuss_previews"]
    keywords: str | None
    alternatives: list[str]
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
    return bool(
        LITERAL.search(message)
        or any(k == "adv_q" or (k == "search_field" and v != "all_fields") for k, v in pairs)
    )


def replace(pairs: Pairs, field: str, value: str | None):
    pairs[:] = [
        (k, v) for k, v in pairs if k not in {f"fq[{field}][]", f"include_filters[{field}][]"}
    ]
    if value:
        pairs.append((f"include_filters[{field}][]", value))


def explicit_bounds(message: str, proposal: Proposal, current: Pairs | None = None) -> Proposal:
    """Convert unambiguous English date boundaries to inclusive index years."""
    text = message.casefold()
    if re.search(r"\b(?:not|except|exclude|excluding|or)\b", text):
        return proposal
    updates = {}
    interval = re.search(r"\b(\d{4})\s*(?:to|through|[-–])\s*(\d{4})\b", text)
    between = re.search(r"\bbetween (\d{4}) and (\d{4})\b", text)
    period = interval or between
    if period:
        updates.update(start=int(period[1]), end=int(period[2]))
    boundary = re.compile(r"\b(before |prior to |pre-|after |post-)(\d{4})\b")
    for op, year in boundary.findall(text):
        if op in ("before ", "prior to ", "pre-"):
            updates["end"] = int(year) - 1
        else:
            updates["start"] = int(year) + 1
    # Short date-only follow-ups must not silently replace the current topic.
    residual = text.replace(period[0], " ") if period else text
    residual = boundary.sub(" ", residual)
    # Repeating the current resource class does not change the topic.
    if (f"include_filters[{CLASS}][]", "Maps") in (current or []):
        residual = re.sub(r"\bmaps?\b", "", residual)
    if updates and not re.sub(
        r"\b(?:only|just|the|ones|those|from|and|dated|please)\b|[\s,.?!]", "", residual
    ):
        updates.update(
            action="refine",
            keywords=None,
            alternatives=[],
            place=None,
            relation=None,
            resource_class=None,
            access=None,
            file_format=None,
            remove=[],
        )
    return proposal.model_copy(update=updates)


def simple_keywords(value: str) -> str:
    q = " ".join(value.split())
    if len(q) > 220 or re.search(r"[^\w\s.,’'-]|\b(?:AND|OR|NOT)\b", q):
        raise ValueError("Expected simple keywords")
    return q


BIRD_EYE = re.compile(r"\bbird['’]?s?[- ]eye\b", re.I)


def related_queries(message: str, proposal: Proposal, query: str) -> list[str]:
    """Suggest only topic replacements. Never retry with an empty query or fewer filters."""
    if (
        not query
        or not proposal.keywords
        or re.search(r"\b(?:exactly|only|strictly|must|exclude|without)\b", message, re.I)
    ):
        return []
    candidates = proposal.alternatives[:3]
    # Catalog titles often use the possessive, including when the patron did not.
    if BIRD_EYE.search(message) and proposal.resource_class == "Maps":
        candidates = ["bird's eye view", *candidates, "pictorial"]
    seen = {query.casefold()}
    result = []
    for candidate in candidates:
        try:
            term = simple_keywords(candidate)
        except ValueError:
            continue
        if (
            term.casefold() in seen
            or not any(c.isalpha() for c in term)
            or term.casefold() in {"maps", "map", "datasets", "imagery", "data"}
        ):
            continue
        seen.add(term.casefold())
        result.append(term)
    return result[:3]


async def translate(current: Pairs, p: Proposal) -> tuple[Pairs, list[str] | None]:
    pairs = current.copy()
    if p.keywords is not None:
        q = simple_keywords(p.keywords)
        # Class names in keyword text can eliminate valid hits (e.g. "streetcar maps").
        if p.resource_class:
            redundant = {
                "Maps": {"map", "maps"},
                "Datasets": {"dataset", "datasets"},
                "Imagery": {"imagery"},
            }.get(p.resource_class, set())
            q = " ".join(word for word in q.split() if word.lower() not in redundant)
        if p.resource_class == "Maps" and BIRD_EYE.fullmatch(q.removesuffix(" view")):
            q = "bird's eye view"
        # Avoid requiring an exact textual match on top of a geographic filter.
        if p.place and q.casefold() == p.place.strip().casefold():
            q = ""
        pairs = [(k, v) for k, v in pairs if k != "q"] + [("q", q)]
    for key, name, value in [
        (CLASS, "class", p.resource_class),
        (ACCESS, "access", p.access),
        (FORMAT, "format", p.file_format),
    ]:
        if value or name in p.remove:
            replace(pairs, key, value)
    if "years" in p.remove or p.start is not None or p.end is not None:
        prior = dict(pairs)
        pairs = [(k, v) for k, v in pairs if not k.startswith(YEAR)]
        for name, year in [("start", p.start), ("end", p.end)]:
            if year is None and "years" not in p.remove:
                existing = prior.get(f"{YEAR}[{name}]")
                year = int(existing) if existing else None
            if year is not None:
                if not 1 <= year <= 9999:
                    raise ValueError("Invalid year")
                pairs.append((f"{YEAR}[{name}]", str(year)))
        bounds = dict(pairs)
        if int(bounds.get(YEAR + "[start]", 1)) > int(bounds.get(YEAR + "[end]", 9999)):
            raise ValueError("Inverted date range")
    if p.place or "place" in p.remove:
        pairs = [(k, v) for k, v in pairs if not k.startswith(GEO) and k != "geo_label"]
    if p.place:
        if len(p.place) > 100 or not re.fullmatch(r"[\w ,.'’-]+", p.place):
            raise ValueError("Invalid place")
        places = await build_nominatim_search_response(
            query=p.place, limit=5, accept_language="en", self_url=""
        )
        choices = [row["attributes"] for row in places["data"]]
        # A single exact label outranks prefix matches like Iowa County for Iowa.
        label = p.place.casefold()
        exact = [
            x
            for x in choices
            if label in {x["display_name"].casefold(), x["display_name"].split(",")[0].casefold()}
        ]
        # A map of a named water body is usually about the feature. A
        # rectangular overlap also retrieves unrelated maps of nearby places.
        # Respect explicit spatial constraints and existing map filters.
        if (
            exact
            and not p.relation
            and not any(k.startswith(GEO) for k, _ in current)
            and all(
                x.get("placetype") in {"lake", "river", "reservoir", "sea", "ocean"} for x in exact
            )
        ):
            topic = dict(pairs).get("q", "") if p.keywords is not None else ""
            name = p.place.strip()
            if label not in topic.casefold():
                topic = f"{name} {topic}".strip()
            return [(k, v) for k, v in pairs if k != "q"] + [("q", simple_keywords(topic))], []
        if exact:
            choices = exact
        if len(choices) != 1:
            return current, [x["display_name"][:180] for x in choices] or None
        place = choices[0]
        pairs.append(("geo_label", place["display_name"]))
        for key, value in {
            "type": "bbox",
            "field": "dcat_bbox",
            "top_left][lat": place["max_latitude"],
            "top_left][lon": place["min_longitude"],
            "bottom_right][lat": place["min_latitude"],
            "bottom_right][lon": place["max_longitude"],
        }.items():
            pairs.append((f"{GEO}[{key}]", str(value)))
    if (p.place or p.relation) and any(k.startswith(GEO) for k, _ in pairs):
        pairs = [(k, v) for k, v in pairs if k != GEO + "[relation]"]
        pairs.append((GEO + "[relation]", p.relation or "intersects"))
    return pairs, []


def arguments(pairs: Pairs) -> dict:
    search = SearchService()
    params = dict(pairs)
    encoded = urlencode(list(dict.fromkeys(pairs)))
    includes, excludes = search.extract_new_style_filters(encoded)
    return dict(
        fq=search.extract_filter_queries(encoded),
        include_filters=includes,
        exclude_filters=excludes,
        include_filter_operator="and",
        adv_q=validate_adv_q(json.loads(params["adv_q"])) if "adv_q" in params else None,
    )


async def eligible_ids(pairs: Pairs, ids: list[str], *, match_keywords: bool = False) -> list[str]:
    """Apply catalog scope to arbitrary selections and dictionary parents."""
    if not ids:
        return []
    service = SearchService()
    params = SearchParams(
        query=dict(pairs).get("q") if match_keywords else None,
        index_name=service.index_name,
        **arguments(pairs),
    )
    if params.query:
        await prepare_matching(params)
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


async def search_ids(pairs: Pairs) -> tuple[list[str], int]:
    criteria = arguments(pairs)
    params = dict(pairs)
    result = await SearchService().search(
        q=params.get("q"),
        limit=8,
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


EVIDENCE_FIELDS = (
    "dct_title_s",
    "dct_description_sm",
    "dct_temporal_sm",
    "gbl_indexYear_im",
    "dct_spatial_sm",
    "dct_format_s",
    "dct_accessRights_s",
    "schema_provider_s",
    "gbl_resourceClass_sm",
)


async def evidence(ids: list[str]) -> dict[str, dict[str, str]]:
    stmt = select(resources.c.id, *(resources.c[key] for key in EVIDENCE_FIELDS)).where(
        resources.c.id.in_(ids), *public_rows()
    )
    async with async_session() as session:
        rows = (await session.execute(stmt)).mappings().all()
    result = {}
    for row in rows:
        fields = {}
        for key in EVIDENCE_FIELDS:
            value = row[key]
            if value:
                fields[key] = (
                    ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                )[:500]
        if fields.get("dct_title_s"):
            result[row["id"]] = fields
    return {rid: result[rid] for rid in ids if rid in result}
