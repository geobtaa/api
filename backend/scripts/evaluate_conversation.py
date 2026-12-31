"""Run the versioned pilot cases. Live mode calls OpenAI under the shared budget."""

import argparse
import asyncio
import json
import math
import statistics
import time
from pathlib import Path

from app.elasticsearch.client import es
from app.services.conversation import catalog, dictionary
from app.services.conversation.provider import BILLION, Provider
from app.services.conversation.service import Turn, respond
from db.session import async_engine

CASES = json.loads((Path(__file__).parents[1] / "tests/fixtures/conversation_v1.json").read_text())
KEYS = {
    "class": f"include_filters[{catalog.CLASS}][]",
    "access": f"include_filters[{catalog.ACCESS}][]",
    "format": f"include_filters[{catalog.FORMAT}][]",
    "start": catalog.YEAR + "[start]",
    "end": catalog.YEAR + "[end]",
    "place": "geo_label",
}


def metrics(ranked, relevant):
    hits = [row["parent"] in relevant for row in ranked]

    def dcg(values):
        return sum(int(hit) / math.log2(i + 2) for i, hit in enumerate(values[:10]))

    return sum(hits[:50]) / len(relevant), dcg(hits) / dcg([True] * len(relevant))


async def compare(p):
    rows = await dictionary.scoped_rows([])
    scores = {"lexical": [], "expanded": [], "hybrid": []}
    for query, phrase in CASES["dictionary"]:
        relevant = {r["parent"] for r in rows.values() if phrase in r["definition"].lower()}
        if not relevant:
            continue
        for method, ranked in (await dictionary.rankings(query, rows, p, evaluate=True)).items():
            scores[method].append(metrics(ranked, relevant))
    for method, values in scores.items():
        if values:
            recall, ndcg = map(statistics.mean, zip(*values, strict=True))
            print(f"{method} n={len(values)} Recall@50={recall:.3f} nDCG@10={ndcg:.3f}")
        else:
            print(f"{method}: no matching dictionary labels")


async def evaluate(live, fields):
    p = Provider()
    for q in CASES["keyword"]:
        assert (await respond(Turn(message=q), [], p)).status == "keyword"
    assert p.usage.input_tokens == 0
    print("Keyword routing passed", len(CASES["keyword"]), flush=True)
    try:
        if fields:
            field_provider = Provider(backfill=True)
            await compare(field_provider)
            print(f"Dictionary cost ${field_provider.usage.cost_nanodollars / BILLION:.6f}")
        if live:
            passed = 0
            durations = []
            for i, (q, expected) in enumerate(CASES["questions"], 1):
                start = time.monotonic()
                p.calls = 0
                result = await respond(Turn(message=q), [], p)
                actual = dict(result.search_params)
                ok = (
                    result.status == "clarify"
                    if "clarify" in expected
                    else all(
                        str(v).lower()
                        in (actual.get(KEYS[k]) or actual.get(catalog.SPATIAL, "")).lower()
                        if k == "place"
                        else str(v) == actual.get(KEYS[k])
                        for k, v in expected.items()
                    )
                )
                passed += int(ok)
                durations.append(time.monotonic() - start)
                print(i, result.status, ok, round(durations[-1], 2), result.search_url, flush=True)
                if result.citations:
                    print(result.answer, [(c.id, c.field, c.excerpt) for c in result.citations])
            p95 = sorted(durations)[math.ceil(len(durations) * 0.95) - 1]
            print(f"Interpretation {passed}/{len(durations)}, p95={p95:.2f}s")
        print(f"Measured API cost ${p.usage.cost_nanodollars / BILLION:.6f}")
    finally:
        await es.close()
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run the conversational cases")
    parser.add_argument("--dictionary", action="store_true", help="Compare dictionary retrievers")
    options = parser.parse_args()
    asyncio.run(evaluate(options.live, options.dictionary))
