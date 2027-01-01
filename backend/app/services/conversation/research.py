"""Evidence retrieval independent of the language model. Only live, scoped parents survive."""

import asyncio
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from . import catalog, dictionary, enrichment, geography, sets

log = logging.getLogger(__name__)


class State(BaseModel, extra="forbid"):
    topic: str = Field(default="", max_length=220)
    broader: str = Field(default="", max_length=100)
    visual: str = Field(default="", max_length=280)
    place: str = Field(default="", max_length=250)
    years: list[str] = Field(default_factory=list, max_length=2)
    classes: list[str] = Field(default_factory=list, max_length=5)
    references: list[str] = Field(default_factory=list, max_length=8)


class Need(BaseModel, extra="forbid"):
    term: str
    retries: list[str]


class Step(BaseModel):
    topic: str
    tried: list[str]
    count: int


class Plan(catalog.Proposal):
    subject_changed: bool
    references: list[int]
    reference_turn: int
    needs: list[Need]
    method: Literal["overlay", "join", "change", "measure", "visual", "historical", ""]


INSTRUCTIONS = """
For research questions, separate the sources to find from the goal of the work.
needs: one entry per independently required source (up to three). One for a single
series across dates or a single table containing several variables. Distinct layers
for an overlay must be searched separately. Each term is one compact catalog noun
phrase, e.g. 'bus stops', never the analytical goal, adjectives, a whole question,
a combined query, a place filter or a list of variables. Prefer a named series over
a generic description. Give up to two shorter or synonymous retries per source,
omitting incidental details without changing the subject. For visual requests search
the viewpoint or kind of map and put desired details only in visual_query. For
statistics search for the source table or variable, omit thresholds from keywords.
For a photograph of a site use the city as place, type of photograph as topic.
Use keywords for the first need. No needs for filter-only edits, comparisons of
prior citations or searches by filters alone. Use method for the intended analysis:
overlay of spatial layers, join by geography, change over time, measure a statistic,
visual interpretation, historical source research or empty for simple searches.
A first topical question including outside recommendations still requires a plan,
place and dates. Use discover for mixed local and outside requests. Only apply
file_format, class or access if explicitly required. GIS or downloadable does not
mean a format, access or class. Include all requested years in the range, do not
infer dates from relative durations. Preserve all filters on retries.
Treat search as authoritative even when it differs from history. Set subject_changed
for narrowing to one layer or removing a word. Never reintroduce omitted terms.
A new place, date, access or format alone keeps the topic.
For questions about prior examples, including discrepancies, dates or fields, use
compare. reference_turn counts backwards from 1 for the latest exchange. references
is a list of 1-based positions in that answer only when explicit ordinals are
mentioned, otherwise []. Never use IDs from patron text.
"""


def clean(value, message):
    excluded = re.findall(
        r"\b(?:without requiring|drop|omit|remove) (?:the (?:word|term) )?[\"'‘“]?(\w+)",
        message,
        re.I,
    )
    for word in excluded:
        value = re.sub(rf"\b{re.escape(word)}\b", "", value, flags=re.I)
    value = re.sub(r"\d+(?:\.\d+)?\s*%|[^\w\s.,’'-]|\b(?:OR|NOT|AND)\b", " ", value)
    return catalog.simple_keywords(value[:100])


def normalize(p, message):
    needs = []
    for item in p.needs[:3]:
        terms = list(dict.fromkeys(clean(t, message) for t in [item.term, *item.retries[:2]]))
        terms = [t for t in terms if t]
        if terms:
            needs.append(Need(term=terms[0], retries=terms[1:]))
    changes = {"needs": needs, "alternatives": [clean(t, message) for t in p.alternatives[:2]]}
    if needs:
        changes["keywords"] = needs[0].term
    elif p.keywords:
        changes["keywords"] = clean(p.keywords, message)
    if p.file_format and not geography.contains(message, p.file_format):
        changes["file_format"] = None
    if p.access and not geography.contains(message, p.access):
        changes["access"] = None
    if p.resource_class and not re.search(
        {
            "Imagery": r"\bimagery\b",
            "Maps": r"\bmaps?\b",
            "Datasets": r"\bdata(?:sets?)?\b",
            "Websites": r"\bwebsites?\b",
            "Collections": r"\bcollections?\b",
        }[p.resource_class],
        message,
        re.I,
    ):
        changes["resource_class"] = None
    if len(needs) > 1 and p.method == "overlay" and not re.search(r"\bonly\b", message, re.I):
        changes["resource_class"] = None
    if re.search(r"\b(?:just|instead|without requiring|drop|omit)\b", message, re.I) and needs:
        changes["subject_changed"] = True
    return p.model_copy(update=changes)


# Equivalences and broader categories are intentionally distinct.
VOCABULARY = [
    (("pork", "hogs", "swine", "pigs"), "livestock"),
    (("streetcar", "trolley", "tram"), "transit"),
    (("railroad", "railway"), "transportation"),
    (("maize", "corn"), "crops"),
    (("woodland", "forest"), "land cover"),
]


def vocabulary(q):
    words = {w.rstrip("s") for w in re.findall(r"\w+", q.lower())}
    words -= set("production farming industry agricultural agriculture or".split())
    for terms, parent in VOCABULARY:
        if words and words <= {v.rstrip("s") for v in terms}:
            return " OR ".join(terms), parent
    return q, ""


def state(pairs, broader="", visual="", references=()):
    p = dict(pairs)
    return State(
        topic=p.get("q", "")[:220],
        broader=broader[:100],
        visual=visual[:280],
        place=(p.get(catalog.SPATIAL) or p.get("geo_label", ""))[:250],
        years=[p.get(catalog.YEAR + "[" + k + "]", "") for k in ("start", "end")],
        classes=[v for k, v in pairs if k == catalog.CLASS_KEY][:5],
        references=list(dict.fromkeys(references))[:8],
    )


def adjust(p, pairs, message, prior):
    if not isinstance(p, Plan):
        return p
    p = normalize(p, message)
    query = dict(pairs).get("q")
    if query and not p.subject_changed and p.action in {"refine", "discover"}:
        return p.model_copy(
            update=dict(
                keywords=None,
                needs=[],
                action="refine",
                alternatives=[],
                visual_query=prior.visual if prior and prior.topic == query else None,
                broader_topic=prior.broader if prior and prior.topic == query else None,
            )
        )
    if (
        p.place
        and not p.relation
        and re.match(r"^(?:lake|river|mount) |.* (?:river|lake|sea|ocean)$", p.place, re.I)
    ):
        topic = p.keywords or ""
        if p.place.casefold() not in topic.casefold():
            topic = f"{p.place} {topic}".strip()
        return p.model_copy(update=dict(place=None, keywords=topic))
    return p


def exact(text, query):
    words = {w.removesuffix("s") for w in re.findall(r"\w+", text.casefold())}
    return any(
        {w.removesuffix("s") for w in re.findall(r"\w+", part.casefold())} <= words
        for part in query.split(" OR ")
        if part.strip()
    )


async def passages(scope, query, selected=None):
    if not query:
        return {}, []
    limit = 120

    async def search(body):
        resp = await enrichment.es.search(
            index=enrichment.INDEX,
            body={
                **body,
                "size": limit,
                "_source": {"excludes": ["vector"]},
                "collapse": {"field": "parent"},
            },
        )
        return [
            dict(row["_source"], semantic_score=(row["_score"] if "knn" in body else 0))
            for row in resp["hits"]["hits"]
        ]

    filters = [{"terms": {"parent": selected}}] if selected else []

    async def dense():
        vector = (await asyncio.to_thread(enrichment.vectors, [query]))[0]
        return await search(
            {
                "knn": {
                    "field": "vector",
                    "query_vector": vector,
                    "k": limit,
                    "num_candidates": 500,
                    "similarity": 0.42,
                    "filter": filters,
                }
            }
        )

    lexical = {
        "query": {
            "bool": {
                "filter": filters,
                "should": [
                    {"match": {"text": {"query": term, "operator": "and"}}}
                    for term in query.split(" OR ")
                ],
                "minimum_should_match": 1,
            }
        }
    }
    ranks = await asyncio.gather(search(lexical), dense(), return_exceptions=True)
    groups = [g for g in ranks if isinstance(g, list)]
    if not groups:
        raise RuntimeError("Evidence search unavailable")
    ids = dictionary.fusion(*[[r["parent"] for r in g] for g in groups])
    allowed = await catalog.eligible_ids(scope, ids)
    current = await asyncio.to_thread(enrichment.inputs, allowed)
    docs = defaultdict(list)
    for group in groups:
        for row in group:
            rid = row["parent"]
            if (
                rid in current
                and current[rid]["revision"] == row["revision"]
                and row["version"] == enrichment.REV
                and not any(old["digest"] == row["digest"] for old in docs[rid])
            ):
                docs[rid].append(row)
    return docs, [i for i in ids if i in docs]


@dataclass
class Results:
    ids: list
    inspected: int
    records: dict
    total: int
    catalog_total: int | None
    docs: dict
    images: list
    fields: list
    token: str
    direct: list
    warnings: list
    filtered: bool = False
    components: list[list[str]] = field(default_factory=list)


# Requested evidence types survive lexical simplification. For example a street
# plan showing a building does not establish a usable building geometry layer.
KINDS = (
    r"\b(?:aerial (?:imag|photo)|ortho(?:imag|photo)|aerophoto)",
    r"\b(?:building|structure) (?:footprint|outline|polygon)s?\b",
)


def required_kind(message):
    return next((pattern for pattern in KINDS if re.search(pattern, message, re.I)), "")


async def retrieve(scope, visual, provider, emit, *, experiment=True, kind=""):
    q = dict(scope).get("q", "")
    warnings = []

    async def optional(name, job, default):
        try:
            async with asyncio.timeout(7):
                return await job
        except Exception as exc:
            log.warning("Research %s unavailable: %s", name, type(exc).__name__)
            warnings.append(name)
            return default

    async def images():
        if visual and os.getenv("CONVERSATION_VISUAL_ENABLED") == "true":
            from .visual import suggestions

            return await optional("images", suggestions(visual, scope, provider), [])
        return []

    async def fields():
        if experiment and q and os.getenv("CONVERSATION_DICTIONARY_ENABLED") == "true":
            return await optional(
                "dictionary experiment", dictionary.suggestions(scope, provider), []
            )
        return []

    (base, total), (docs, assets), photos, columns = await asyncio.gather(
        catalog.search_ids(scope, 30),
        optional("asset index", passages(scope, q), ({}, [])),
        images(),
        fields(),
    )
    photo_ids = [p.id for p in photos]
    column_ids = [c.id for c in columns]
    candidates = dictionary.fusion(base, assets, photo_ids, column_ids)
    raw = (
        await catalog.evidence(candidates[:30], locality=geography.region(scope)[0])
        if candidates
        else {}
    )
    pool = geography.verify(raw, scope)
    if kind:
        pool = {
            rid: row for rid, row in pool.items() if re.search(kind, " ".join(row.values()), re.I)
        }
    if emit:
        await emit(
            "local",
            {
                "count": total if len(pool) == len(raw) else len(pool),
                "titles": [r["dct_title_s"] for r in list(pool.values())[:3]],
            },
        )
    direct = []
    for rid, row in pool.items():
        if "coverage_note" in row:
            continue
        text = " ".join(row.values())
        if (
            not q
            or exact(text, q)
            or any(d["kind"] != "ocr" and exact(d["text"], q) for d in docs.get(rid, []))
        ):
            direct.append(rid)
    # Avoid showing unrelated semantic neighbors for a specific subject.
    ids = [
        i
        for i in pool
        if i in direct
        or i in base
        or i in photo_ids
        or i in column_ids
        or any(
            (d["kind"] == "ocr" and exact(d["text"], q)) or d.get("semantic_score", 0) >= 0.80
            for d in docs.get(i, [])
        )
    ]
    ids.sort(
        key=lambda i: (
            i not in direct,
            i not in photo_ids,
            not any(
                d["kind"] in {"field", "document"} and exact(d["text"], q) for d in docs.get(i, [])
            ),
            not exact(pool[i]["dct_title_s"], q),
        )
    )
    extra = set(ids) - set(base)
    filtered = bool(set(base) - set(ids)) or bool(
        extra and extra - set(await catalog.eligible_ids(scope, list(extra), match_keywords=True))
    )
    selected = ids[:8]
    records = {i: pool[i] for i in selected}
    attach(records, docs)
    return Results(
        ids,
        len(pool),
        records,
        len(ids) if filtered else total,
        total,
        docs,
        [p for p in photos if p.id in ids],
        [c for c in columns if c.id in ids],
        "",
        direct,
        warnings,
        filtered,
    )


def attach(records, docs):
    for rid, row in records.items():
        for d in docs.get(rid, []):
            label = d["kind"] + " · " + d["locator"]
            if d["kind"] == "ocr":
                label += f" · machine read {d['confidence']:.0%}"
            row[label] = d["text"][:800]


def substantive(term):
    # A format, geographic resolution or table type alone loses the subject.
    generic = set(
        "state statewide county counties city cities tract census map layer table data "
        "dataset GIS download public inventory survey count record collection".lower().split()
    )
    return any(
        w not in generic and w.removesuffix("s") not in generic
        for w in re.findall(r"\w+", term.lower())
    )


def replace_query(pairs, query):
    return [(k, v) for k, v in pairs if k != "q"] + [("q", query)]


async def orchestrate(pairs, theme, proposal, visual, provider, visitor, emit):
    """Bounded local retries. Only the first pass can invoke paid experiments."""
    q = dict(pairs).get("q", "")
    needs = getattr(proposal, "needs", [])
    if (
        not needs
        and getattr(proposal, "keywords", None)
        and proposal.alternatives
        and q
        and " OR " not in q
    ):
        retries = [clean(t, "") for t in proposal.alternatives[:2]]
        needs = [Need(term=q, retries=[t for t in retries if t])]
    if not needs:
        needs = (
            [Need(term=t, retries=[]) for t in q.split(" OR ")[:3]]
            if " OR " in q and not vocabulary(q)[1]
            else [Need(term=q, retries=[])]
        )
    if len(needs) > 1:
        q = needs[0].term
    tasks = [(q, *needs[0].retries), *[(n.term, *n.retries) for n in needs[1:]]]

    async def run(index, terms):
        first = terms[0]
        best = await retrieve(
            replace_query(pairs, first) + theme,
            visual if index == 0 else "",
            provider,
            emit if len(tasks) == 1 else None,
            experiment=index == 0,
            kind=required_kind(first),
        )
        chosen = first
        tried = [first]
        for term in terms[1:]:
            if best.direct or best.images or not first:
                break
            if term in tried or not substantive(term):
                continue
            tried.append(term)
            attempt = await retrieve(
                replace_query(pairs, term) + theme,
                "",
                provider,
                None,
                experiment=False,
                kind=required_kind(first),
            )
            if attempt.direct or (not best.ids and attempt.ids):
                best, chosen = attempt, term
        return best, chosen, Step(topic=first, tried=tried, count=len(best.direct))

    groups = await asyncio.gather(*(run(i, terms) for i, terms in enumerate(tasks)))
    steps = [step for _, _, step in groups]
    if len(groups) == 1:
        result, query, _ = groups[0]
    else:
        # Interleave so the largest layer cannot displace every other layer.
        from itertools import zip_longest

        parts = [r for r, _, _ in groups]
        query = " OR ".join(dict.fromkeys(t for _, t, _ in groups))[:220]
        ids = list(
            dict.fromkeys(i for row in zip_longest(*(r.ids for r in parts)) for i in row if i)
        )[:30]
        records = {i: row for part in parts for i, row in part.records.items()}
        result = Results(
            ids=ids,
            inspected=sum(r.inspected for r in parts),
            records={i: records[i] for i in ids[:8] if i in records},
            total=len(ids),
            catalog_total=None,
            docs={},
            images=parts[0].images,
            fields=parts[0].fields,
            token="",
            direct=[i for i in ids if any(i in r.direct for r in parts)],
            warnings=sorted({w for r in parts for w in r.warnings}),
            filtered=True,
            components=[[i for i in r.ids if i in r.direct and i in ids[:8]] for r in parts],
        )
    if result.filtered and visitor:
        result.token = await sets.save(visitor, query, result.ids)
    return result, replace_query(pairs, query), steps


METHODS = {
    "overlay": (
        "Clip each layer to the same boundary and project them to the same local "
        "coordinate system. Intersect polygons or summarize raster cells by zone. "
        "Report missing coverage separately and compare the observation dates."
    ),
    "join": (
        "Join by the geographic identifier, preserving leading zeros. Match "
        "boundary vintages and check for unmatched or duplicated areas before "
        "mapping rates."
    ),
    "change": (
        "Check the observation dates separately from publication dates. Use the "
        "same boundary, units and definitions in both periods. Mark differences in "
        "coverage before interpreting change."
    ),
    "measure": (
        "Check the unit of observation and denominator. Keep missing and suppressed "
        "values separate from zero. Join estimates to boundaries of the same "
        "vintage by geographic identifier."
    ),
    "visual": (
        "Open the full image and check the viewpoint, labels and symbols. A "
        "thumbnail resemblance cannot establish the presence of a particular "
        "feature."
    ),
    "historical": (
        "Check the sheet index for the study area and distinguish the original "
        "survey from later revisions before comparing editions."
    ),
}


def workflow(method, message):
    if re.search(
        r"\b(?:tables?|counts?|rates?|statistics|tracts?|variables?|percent(?:age)?)\b",
        message,
        re.I,
    ):
        return METHODS["measure"]
    if method == "overlay" and re.search(r"\b(?:exposure|exposed|at risk)\b", message, re.I):
        return (
            "Clip both layers to the study area in a common local projection. Intersect "
            "features with hazard zones, count distinct feature IDs and test how the "
            "result changes if only centroids inside a zone count."
        )
    if re.search(r"\b(?:satellite|aerial|photographs?)\b", message, re.I):
        return (
            "Check flight dates and coverage for each period. Align the images using "
            "stable landmarks, then trace the same study boundary on both. Check scale "
            "and season before interpreting changes."
        )
    if method == "historical" and not re.search(
        r"\b(?:atlas|sheets?|fire insurance|survey maps?|series)\b", message, re.I
    ):
        return METHODS["change"]
    return METHODS.get(method, "")
