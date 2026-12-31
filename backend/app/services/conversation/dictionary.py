"""Small, isolated field-level retrieval experiment. Never modifies catalog totals."""

import hashlib
import os
from collections import defaultdict
from urllib.parse import quote

from sqlalchemy import select

from app.elasticsearch.client import es
from db.models import resource_data_dictionaries as dictionaries
from db.models import resource_data_dictionary_entries as entries
from db.models import resources
from db.session import async_session

from .catalog import Pairs, eligible_ids, public_rows
from .provider import EMBEDDING_MODEL, Provider

INDEX = os.getenv("ELASTICSEARCH_INDEX", "btaa_geospatial_api") + "-dictionary-pilot-v1"
MAX_FIELDS = 10000
MAPPING = {
    "dynamic": "strict",
    "properties": {
        "parent": {"type": "keyword"},
        "title": {"type": "text"},
        "name": {"type": "text"},
        "definition": {"type": "text"},
        "vector": {"type": "dense_vector", "dims": 512, "index": True, "similarity": "cosine"},
    },
}
EXPANSIONS = {
    "income": "earnings wages salary benefits",
    "housing": "dwelling occupancy rent",
    "education": "school attainment degree",
    "employment": "occupation labor workforce",
    "commute": "transportation travel work",
    "population": "persons inhabitants",
}


def passage(row: dict) -> str:
    return f"{row['title'][:300]}\n{row['name']}\n{row['definition'][:1400]}"


def fingerprint(row: dict) -> str:
    key = ":".join(
        [
            EMBEDDING_MODEL,
            "512",
            row["parent"],
            str(row["entry"]),
            row["title"],
            row["name"],
            row["definition"],
        ]
    )
    return hashlib.sha256(key.encode()).hexdigest()


async def snapshot(limit=MAX_FIELDS) -> dict[str, dict]:
    # Positive field selection is intentional. The full dictionaries also contain staff notes.
    stmt = (
        select(
            entries.c.id.label("entry"),
            resources.c.id.label("parent"),
            resources.c.dct_title_s.label("title"),
            entries.c.field_name.label("name"),
            entries.c.definition,
        )
        .select_from(
            resources.join(dictionaries, resources.c.id == dictionaries.c.resource_id).join(
                entries, entries.c.resource_data_dictionary_id == dictionaries.c.id
            )
        )
        .where(
            *public_rows(),
            resources.c.dct_accessRights_s == "Public",
            resources.c.dct_title_s.is_not(None),
            entries.c.definition.is_not(None),
            entries.c.definition != "",
        )
        .order_by(entries.c.id)
        .limit(limit)
    )
    async with async_session() as session:
        rows = (await session.execute(stmt)).mappings().all()
    return {fingerprint(row): dict(row) for row in rows}


async def scoped_rows(pairs: Pairs, limit=MAX_FIELDS):
    rows = await snapshot(limit)
    parents = list(dict.fromkeys(row["parent"] for row in rows.values()))
    allowed = set(await eligible_ids(pairs, parents))
    return {key: row for key, row in rows.items() if row["parent"] in allowed}


async def sync_plan(limit=MAX_FIELDS):
    rows = await scoped_rows([], limit)
    indexed = set()
    if await es.indices.exists(index=INDEX):
        response = await es.search(index=INDEX, body={"size": MAX_FIELDS, "_source": False})
        indexed = {hit["_id"] for hit in response["hits"]["hits"]}
    return {i: r for i, r in rows.items() if i not in indexed}, indexed - rows.keys(), len(rows)


async def sync_fields(new: dict, stale: set, provider: Provider):
    if not await es.indices.exists(index=INDEX):
        await es.indices.create(index=INDEX, mappings=MAPPING)
    if stale:
        await es.delete_by_query(
            index=INDEX, query={"ids": {"values": sorted(stale)}}, refresh=True
        )
    keys = list(new)
    try:
        for pos in range(0, len(keys), 32):
            batch = keys[pos : pos + 32]
            vectors = await provider.embed([passage(new[i]) for i in batch])
            operations = []
            for key, vector in zip(batch, vectors, strict=True):
                row = new[key]
                operations.extend(
                    [
                        {"index": {"_id": key}},
                        {
                            "vector": vector,
                            **{k: row[k] for k in ("parent", "title", "name", "definition")},
                        },
                    ]
                )
            result = await es.bulk(index=INDEX, operations=operations)
            if result["errors"]:
                raise RuntimeError("Dictionary bulk indexing failed. Rerun to resume.")
    finally:
        await es.indices.refresh(index=INDEX)


def expanded(query: str):
    return " ".join(
        [query] + [EXPANSIONS[word] for word in query.lower().split() if word in EXPANSIONS]
    )


def fusion(*rankings: list[str]) -> list[str]:
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, key in enumerate(ranking, 1):
            scores[key] += 1 / (60 + rank)
    return sorted(scores, key=scores.get, reverse=True)


def group(keys, rows, limit=50):
    best = {}
    for key in keys:
        if key in rows:
            row = rows[key]
            best.setdefault(row["parent"], row)
            if len(best) == limit:
                break
    return list(best.values())


async def rankings(query: str, rows: dict, provider: Provider, *, evaluate=False):
    if not rows or not await es.indices.exists(index=INDEX):
        return {"lexical": [], "expanded": [], "hybrid": []}
    # Match only live content hashes. Old definitions cannot surface between refreshes.
    scope = {"ids": {"values": list(rows)}}

    async def search(body):
        result = await es.search(index=INDEX, body={**body, "_source": False, "size": 250})
        return [h["_id"] for h in result["hits"]["hits"]]

    async def lexical(text):
        return await search(
            {
                "query": {
                    "bool": {
                        "filter": [scope],
                        "must": [
                            {
                                "multi_match": {
                                    "query": text,
                                    "fields": ["name^2", "definition", "title"],
                                }
                            }
                        ],
                    }
                }
            }
        )

    words = await lexical(query)
    extra = await lexical(expanded(query)) if evaluate else []
    vector = (await provider.embed([query]))[0]
    semantic = await search(
        {
            "knn": {
                "field": "vector",
                "query_vector": vector,
                "k": 250,
                "num_candidates": 500,
                "filter": scope,
                "similarity": 0.35,
            }
        }
    )
    return {
        "lexical": group(words, rows),
        "expanded": group(extra, rows),
        "hybrid": group(fusion(words, semantic), rows),
    }


async def suggestions(pairs: Pairs, provider: Provider):
    from .service import Citation

    rows = await scoped_rows(pairs)
    ranked = await rankings(dict(pairs)["q"], rows, provider)
    return [
        Citation(
            id=row["parent"],
            title=row["title"],
            field=row["name"],
            excerpt=row["name"] + " — " + row["definition"],
            url="/resources/" + quote(row["parent"], safe=""),
        )
        for row in ranked["hybrid"][:3]
    ]
