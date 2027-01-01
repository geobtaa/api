"""Score two independent structured extractions. This command makes no remote calls."""

import argparse
import asyncio
import json
import os
from pathlib import Path

from app.services.conversation import assessment, enrichment, research, structured
from scripts.benchmark_consistency import compare_runs
from scripts.benchmark_retrieval import keyed, read


def read_capture(folder, rid, passages):
    key = structured.key(rid, passages)
    path = folder / (key.split(":")[1] + ".json")
    data = json.loads(path.read_text())
    if data["key"] != key:
        raise ValueError("Mismatched evidence snapshot")
    return structured.Extraction.model_validate(data["result"])


async def replay(cases, folder):
    rows = []
    for case in cases:
        records = case.get("records", {})
        steps = [research.Step.model_validate(s) for s in case.get("steps", [])]
        ids = case.get("ids", [])
        result = research.Results(
            ids,
            len(records),
            records,
            len(ids),
            None,
            {},
            [],
            [],
            "",
            [],
            [],
            candidates=case.get("candidates", []),
        )
        captured = {
            rid: read_capture(folder, rid, structured.packet(row)) for rid, row in records.items()
        }

        async def load(_model, rid, _passages, source=captured):
            return source[rid]

        by_record = await structured.review(None, steps, result, loader=load)
        assessment.apply_reviews(steps, result, by_record)
        if result.warnings:
            raise ValueError(f"Incomplete structured review for {case['project']}")
        rows.append(
            dict(
                project=case["project"],
                retrieved=ids,
                reviewed=list(records),
                skipped=case.get("skip", False),
                selected=list(result.records),
                direct=result.direct,
                assessments=[
                    dict(target=i, **a.model_dump())
                    for i, s in enumerate(steps, 1)
                    for a in s.assessments
                ],
            )
        )
    return rows


async def evaluate(cases, folders, plans, judgments):
    if keyed(cases).keys() != keyed(plans).keys():
        raise ValueError("Project manifest mismatch")
    runs = []
    for folder in folders:
        structured.encode.cache_clear()
        first = await replay(cases, folder)
        structured.encode.cache_clear()
        if first != list(reversed(await replay(list(reversed(cases)), folder))):
            raise ValueError("Same extraction produced a different result")
        runs.append(first)
    result = compare_runs(*runs, plans, judgments)
    result["encoder"] = enrichment.REV if os.getenv("CONVERSATION_MODEL_DIR") else None
    result["rankings"] = runs
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cases", "first", "second", "judgments", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output filename")
    cases = [json.loads(f.read_text()) for f in sorted(args.cases.glob("case*.json"))]
    results = asyncio.run(
        evaluate(
            cases,
            [args.first, args.second],
            read("research_replay"),
            json.loads(args.judgments.read_text()),
        )
    )
    with args.output.open("x") as stream:
        json.dump(results, stream, ensure_ascii=False)


if __name__ == "__main__":
    main()
