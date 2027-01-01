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
SPATIAL = "include_filters[dct_spatial_sm][]"
CLASS_KEY = f"include_filters[{CLASS}][]"
SWINE = re.compile(r"\b(?:pork|hogs?|swine|pigs?)\b", re.I)
SWINE_QUERY = "pork OR hogs OR swine OR pigs"
BOTH = re.compile(r"\b(?:data(?:sets?)? (?:or|and) maps?|maps? (?:or|and) data(?:sets?)?)\b", re.I)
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
            "research_set",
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


def confirmation(message: str, pairs: Pairs) -> Proposal | None:
    """Recheck the current topic when a patron questions a zero-result answer."""
    query = dict(pairs).get("q", "")
    if not query or not re.match(r"^(?:so,? )?are there (?:really )?no\b", message, re.I):
        return None
    rest = message.casefold()
    place = dict(pairs).get(SPATIAL) or dict(pairs).get("geo_label", "").split(",")[0]
    if place:
        rest = rest.replace(place.casefold(), " ")
    if query == SWINE_QUERY:
        rest = re.sub(r"\b(?:pork|swine|hogs?|pigs?)(?: industry)?\b", " ", rest)
    else:
        rest = rest.replace(query.casefold(), " ")
    resource_class = None
    if not BOTH.search(rest):
        if re.search(r"\bmaps?\b", rest):
            resource_class = "Maps"
        elif re.search(r"\bdata(?:sets?)?\b", rest):
            resource_class = "Datasets"
    rest = re.sub(r"\b(?:after|before) \d{4}\b", " ", rest)
    rest = re.sub(
        r"\b(?:so|are|there|really|no|maps?|data(?:sets?)?|in|of|for|from|the|or|and)\b", " ", rest
    )
    if rest.strip(" ,?.!"):
        return None  # New subject, constraint or location. Let the planner interpret it.
    return Proposal(
        action="refine",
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
        resource_class=resource_class,
        access=None,
        file_format=None,
        remove=[],
        clarification=None,
    )


def explicit_bounds(message: str, proposal: Proposal, current: Pairs | None = None) -> Proposal:
    """Convert unambiguous English date boundaries to inclusive index years."""
    text = message.casefold()
    if re.search(r"\b(?:not|except|exclude|excluding|or)\b", BOTH.sub("", text)):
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
    if BOTH.search(text):
        residual = BOTH.sub("", boundary.sub(" ", text.replace(period[0], " ") if period else text))
        residual = re.sub(r"\b(?:let['’]s|find|show|me|a|some|any|please)\b", "", residual)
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
        query == SWINE_QUERY
        or (proposal.broader_topic and not proposal.visual_query and not proposal.visual_style)
        or re.search(r"\b(?:particularly|especially|specifically|strictly)\b", message, re.I)
        or not query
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


def resolve_settlement(places: list[dict], current: Pairs) -> list[dict]:
    """Prefer an existing region or a clearly dominant city among exact namesakes."""
    if len(places) < 2 or not all(
        p.get("placetype") in {"city", "town", "village", "hamlet"} for p in places
    ):
        return places
    # A patron's active geography takes priority over global prominence.
    regions = {
        value.strip().casefold()
        for key, value in current
        if key in {SPATIAL, "fq[dct_spatial_sm][]", "geo_label"}
    }
    if regions:
        matches = []
        for place in places:
            label = place["display_name"].casefold()
            parts = {part.strip() for part in label.split(",")}
            if regions <= parts | {label}:
                matches.append(place)
        return matches or places
    if any(k.startswith(GEO) for k, _ in current):
        return places
    # Importance measures prominence, not certainty. Require a substantial lead
    # and decline to infer a winner if any candidate lacks a usable rank.
    if not all(p.get("importance", 0) > 0 for p in places):
        return places
    first, second, *_ = sorted(places, key=lambda p: p["importance"], reverse=True)
    if (
        first["placetype"] == "city"
        and first["importance"] >= 0.65
        and first["importance"] - second["importance"] >= 0.15
    ):
        return [first]
    return places


def contextual_place(choices, proposal, current):
    """Resolve only within exact gazetteer matches. A hint cannot create a new filter."""
    if len(choices) < 2 or proposal.relation or not hasattr(proposal, "area_type"):
        return choices
    if any(k == SPATIAL or k == "geo_label" or k.startswith(GEO) for k, _ in current):
        return choices
    if proposal.area_type == "state":
        candidates = [c for c in choices if c.get("placetype") == "state"]
        if len(candidates) == 1:
            return candidates
    hint = (proposal.implied_region or "").strip().casefold()
    if hint:
        candidates = [
            c
            for c in choices
            if hint in {part.strip().casefold() for part in c["display_name"].split(",")[1:]}
        ]
        if len(candidates) == 1:
            return candidates
    return choices


async def translate(current: Pairs, p: Proposal) -> tuple[Pairs, list[str] | None]:
    pairs = current.copy()
    if p.keywords is not None:
        q = SWINE_QUERY if p.keywords == SWINE_QUERY else simple_keywords(p.keywords)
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
        pairs = [
            (k, v) for k, v in pairs if not k.startswith(GEO) and k not in {"geo_label", SPATIAL}
        ]
    if p.place:
        if len(p.place) > 100 or not re.fullmatch(r"[\w ,.'’-]+", p.place):
            raise ValueError("Invalid place")
        name = p.place.strip()
        if name.casefold().rstrip(".") == "mpls":
            name = "Minneapolis"
        places = await build_nominatim_search_response(
            query=name, limit=5, accept_language="en", self_url=""
        )
        choices = [row["attributes"] for row in places["data"]]
        # A single exact label outranks prefix matches like Iowa County for Iowa.
        label = name.casefold()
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
            if label not in topic.casefold():
                topic = f"{name} {topic}".strip()
            return [(k, v) for k, v in pairs if k != "q"] + [("q", simple_keywords(topic))], []
        if exact:
            choices = exact
            if "," not in label and not p.relation:
                choices = resolve_settlement(contextual_place(exact, p, current), current)
        elif "," in label and hasattr(p, "area_type"):
            parts = [v.strip() for v in label.split(",")]
            qualified = [
                c
                for c in choices
                if set(parts) <= {v.strip().casefold() for v in c["display_name"].split(",")}
            ]
            if qualified or hasattr(p, "areas"):
                choices = qualified
        elif hasattr(p, "areas"):
            choices = []
        if len(choices) != 1:
            return current, [x["display_name"][:180] for x in choices] or None
        place = choices[0]
        # Default state discovery should match cataloged coverage, including
        # nationwide data with state tags. Bbox overlap admits adjacent states.
        if (
            place.get("placetype") == "state"
            and not p.relation
            and place["display_name"].endswith(", United States")
        ):
            pairs.append((SPATIAL, place["display_name"].split(",")[0]))
            return pairs, []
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


def refine_scope(
    message: str, proposal: Proposal, pairs: Pairs, previous: Pairs, *, controlled=True
) -> Pairs:
    """Apply explicit alternatives and retain a specific topic across class/date edits."""
    if BOTH.search(message):
        replace(pairs, CLASS, None)
        pairs = [(k, v) for k, v in pairs if k != "include_filter_operator"]
        pairs.extend(
            [(CLASS_KEY, "Maps"), (CLASS_KEY, "Datasets"), ("include_filter_operator", "or")]
        )
    elif proposal.resource_class or "class" in proposal.remove:
        pairs = [(k, v) for k, v in pairs if k != "include_filter_operator"]
    query = dict(pairs).get("q", "")
    if not controlled:
        return pairs
    # Use only controlled equivalents for a simple industry subject. Never
    # interpolate a user's input into Boolean catalog syntax.
    if (
        SWINE.search(message)
        and not re.search(r"\b(?:not|without|exclude|except)\b", message, re.I)
        and (
            re.fullmatch(
                r"(?:agricultur\w* )?(?:pork|hogs?|pigs?|swine)(?: industry| production| farming)?",
                query,
                re.I,
            )
            or re.search(
                r"\b(?:particularly|especially|specifically) (?:the )?(?:pork|hogs?|pigs?|swine)\b",
                message,
                re.I,
            )
        )
    ) or (
        dict(previous).get("q") == SWINE_QUERY
        and proposal.action == "refine"
        and SWINE.search(query)
        and not re.search(r"\b(?:not|without|exclude|except)\b", message, re.I)
    ):
        pairs = [(k, v) for k, v in pairs if k != "q"] + [("q", SWINE_QUERY)]
    return pairs


def broader_topic(message: str, proposal: Proposal, query: str) -> str:
    if not query or re.search(r"\b(?:only|strictly|exactly|exclude|without)\b", message, re.I):
        return ""
    if query == SWINE_QUERY:
        return "livestock"
    if not proposal.broader_topic or proposal.visual_query or proposal.visual_style:
        return ""
    try:
        term = simple_keywords(proposal.broader_topic)
    except ValueError:
        return ""
    if term.casefold() in {query.casefold(), "map", "maps", "data", "datasets"}:
        return ""
    return term if any(c.isalpha() for c in term) else ""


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


EVIDENCE_FIELDS = (
    "dct_title_s",
    "dct_description_sm",
    "dct_subject_sm",
    "dct_issued_s",
    "dct_temporal_sm",
    "gbl_indexYear_im",
    "dct_spatial_sm",
    "dct_format_s",
    "dct_accessRights_s",
    "schema_provider_s",
    "gbl_resourceClass_sm",
)


async def evidence(ids: list[str], *, locality: str = "") -> dict[str, dict[str, str]]:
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
            if key == "dct_spatial_sm" and locality and isinstance(value, list):
                # Retain evidence for a matching town in long collection-level lists.
                value = sorted(value, key=lambda v: locality.casefold() not in str(v).casefold())
            if value:
                fields[key] = (
                    ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                )[:500]
        if fields.get("dct_title_s"):
            result[row["id"]] = fields
    return {rid: result[rid] for rid in ids if rid in result}
