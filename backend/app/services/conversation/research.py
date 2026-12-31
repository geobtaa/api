"""Evidence retrieval independent of the language model. Only live, scoped parents survive."""

import asyncio
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass

from pydantic import BaseModel, Field

from . import catalog, dictionary, enrichment, sets

log = logging.getLogger(__name__)


class State(BaseModel, extra="forbid"):
    topic: str = Field(default="", max_length=220)
    broader: str = Field(default="", max_length=100)
    visual: str = Field(default="", max_length=280)
    place: str = Field(default="", max_length=250)
    years: list[str] = Field(default_factory=list, max_length=2)
    classes: list[str] = Field(default_factory=list, max_length=5)
    references: list[str] = Field(default_factory=list, max_length=8)


class Plan(catalog.Proposal):
    subject_changed: bool
    references: list[int]


INSTRUCTIONS = """
Treat search as authoritative, even
when it differs from history. Only set subject_changed if the patron explicitly changes
or refines the subject. A new place, date, access or format alone keeps the topic.
For comparisons references is a list of 1-based positions in the most recent answer
when explicit ordinals are mentioned, otherwise []. Never use IDs from patron text.
"""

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
    query = dict(pairs).get("q")
    if query and not p.subject_changed and p.action in {"refine", "discover"}:
        return p.model_copy(
            update=dict(
                keywords=None,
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
    words = set(re.findall(r"\w+", text.casefold()))
    return any(
        set(re.findall(r"\w+", part.casefold())) <= words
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
    catalog_total: int
    docs: dict
    images: list
    fields: list
    token: str
    direct: list
    warnings: list


async def retrieve(scope, visual, provider, visitor, emit):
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
        if q and os.getenv("CONVERSATION_DICTIONARY_ENABLED") == "true":
            return await optional(
                "dictionary experiment", dictionary.suggestions(scope, provider), []
            )
        return []

    async def first():
        ids, total = await catalog.search_ids(scope, 30)
        if emit:
            top = await catalog.evidence(ids[:3]) if ids else {}
            await emit(
                "local", {"count": total, "titles": [r["dct_title_s"] for r in top.values()]}
            )
        return ids, total

    (base, total), (docs, assets), photos, columns = await asyncio.gather(
        first(), optional("asset index", passages(scope, q), ({}, [])), images(), fields()
    )
    photo_ids = [p.id for p in photos]
    column_ids = [c.id for c in columns]
    candidates = dictionary.fusion(base, assets, photo_ids, column_ids)
    pool = await catalog.evidence(candidates[:30]) if candidates else {}
    direct = []
    for rid, row in pool.items():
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
    token = ""
    extra = set(ids) - set(base)
    if (
        visitor
        and extra
        and extra - set(await catalog.eligible_ids(scope, list(extra), match_keywords=True))
    ):
        token = await sets.save(visitor, q, ids)
    selected = ids[:8]
    records = {i: pool[i] for i in selected}
    attach(records, docs)
    return Results(
        ids,
        len(pool),
        records,
        len(ids) if token else total,
        total,
        docs,
        [p for p in photos if p.id in ids],
        [c for c in columns if c.id in ids],
        token,
        direct,
        warnings,
    )


def attach(records, docs):
    for rid, row in records.items():
        for d in docs.get(rid, []):
            label = d["kind"] + " · " + d["locator"]
            if d["kind"] == "ocr":
                label += f" · machine read {d['confidence']:.0%}"
            row[label] = d["text"][:800]
