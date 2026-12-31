"""Validate fixtures, create randomized review packets, or score completed staff reviews."""

import argparse
import asyncio
import json
import math
import random
import statistics
import time
from pathlib import Path
from urllib.parse import urlencode

from app.services.conversation import catalog, service, sets
from app.services.conversation.provider import Provider

CASES = json.loads((Path(__file__).parents[1] / "tests/fixtures/research_v2.json").read_text())


async def collect(folder):
    folder.mkdir(exist_ok=False, parents=True)
    threads = [[q] for q in CASES["questions"]] + CASES["conversations"]
    for number, thread in enumerate(threads):
        history = []
        params = ""
        state = None
        for step, message in enumerate(thread):
            first = None
            started = time.monotonic()

            async def emit(name, payload, started=started):
                nonlocal first
                if name == "local":
                    first = time.monotonic() - started

            turn = service.Turn(
                message=message, mode="ask", history=history, search_params=params, research=state
            )
            answer = await service.respond(
                turn, [], Provider(backfill=True), visitor="evaluation", emit=emit
            )
            pairs = [(k, v) for k, v in answer.search_params if k != "research_set"]
            key = dict(answer.search_params).get("research_set")
            base, count = await catalog.search_ids(pairs, 30)
            rank = await sets.resolve("evaluation", key, dict(pairs).get("q", "")) if key else base
            choices = list(dict.fromkeys(base[:10] + rank[:10]))
            random.SystemRandom().shuffle(choices)
            label = f"{number:03}-{step}"
            titles = await catalog.evidence(choices) if choices else {}
            review = dict(
                question=thread[: step + 1],
                answer=answer.answer,
                citations=[c.model_dump(exclude={"preview"}) for c in answer.citations],
                records=[
                    dict(id=i, title=titles.get(i, {}).get("dct_title_s", ""), grade=None)
                    for i in choices
                ],
                preserved=None,
                grounded=None,
                linked_total=None,
            )
            private = dict(
                base=base[:10],
                research=rank[:10],
                first=first,
                total=answer.total_count,
                url=answer.search_url,
                actual=len(rank) if key else count,
            )
            for suffix, data in [("review", review), ("key", private)]:
                (folder / f"{label}.{suffix}.json").write_text(json.dumps(data, indent=2))
            state = answer.research
            params = urlencode(answer.search_params)
            history.append(
                service.Exchange(
                    question=message,
                    answer=answer.answer[:1200],
                    citation_ids=[c.id for c in answer.citations],
                    visual_ids=[v.id for v in answer.visual_matches],
                    visual_query=answer.visual_query,
                    related_topic=answer.related_topic,
                )
            )


def dcg(grades):
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(grades[:10]))


def score(folder):
    base = []
    hybrid = []
    times = []
    preserved = []
    grounded = []
    totals = []
    keys = list(folder.glob("*.key.json"))
    if len(keys) != 100 + sum(map(len, CASES["conversations"])):
        raise ValueError("Incomplete evaluation")
    for path in keys:
        k = json.loads(path.read_text())
        row = json.loads(path.with_name(path.name.replace(".key.", ".review.")).read_text())
        grades = {r["id"]: r["grade"] for r in row["records"]}
        if not all(g in (0, 1, 2, 3) for g in grades.values()):
            raise ValueError("Unjudged candidate")
        ideal = dcg(sorted(grades.values(), reverse=True))
        if ideal:
            for name, values in [("base", base), ("research", hybrid)]:
                values.append(dcg([grades[i] for i in k[name]]) / ideal)
        if k["first"] is not None:
            times.append(k["first"])
        if k["total"] is not None:
            totals.append(k["total"] == row["linked_total"] == k["actual"])
        if not path.name.endswith("-0.key.json"):
            preserved.append(row["preserved"] is True)
        if row["citations"]:
            grounded.append(row["grounded"] is True)
    mean = statistics.mean
    metrics = dict(
        baseline=mean(base),
        research=mean(hybrid),
        preservation=mean(preserved),
        grounding=mean(grounded),
        links=mean(totals),
        p95=sorted(times)[math.ceil(0.95 * len(times)) - 1],
    )
    print(metrics)
    return (
        mean(hybrid) >= 1.25 * mean(base) > 0
        and min(mean(preserved), mean(grounded)) >= 0.95
        and all(totals)
        and metrics["p95"] <= 2
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    opt = parser.add_mutually_exclusive_group()
    opt.add_argument("--collect", type=Path)
    opt.add_argument("--score", type=Path)
    args = parser.parse_args()
    assert len(set(CASES["questions"])) == 100
    assert len(CASES["conversations"]) == 30
    print("Validated 100 questions and 30 conversations")
    if args.collect:
        asyncio.run(collect(args.collect))
    if args.score and not score(args.score):
        raise SystemExit("Pilot gates unmet")
