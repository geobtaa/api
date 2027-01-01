"""Offline verification of hybrid verdicts from frozen extraction and review captures."""

import argparse
import asyncio
import json
from collections import defaultdict, deque
from pathlib import Path

from app.services.conversation import assessment, enrichment, hybrid, provider, research
from scripts.benchmark_consistency import compare_runs
from scripts.benchmark_retrieval import read
from scripts.benchmark_structured import read_capture


class RecordedModel:
    """Match calls by their complete input, independent of concurrency order."""

    def __init__(self, trace):
        self.pending = defaultdict(deque)
        self.calls = self.record_calls = 0
        self.missing = []
        for item in trace:
            self.pending[item["key"]].append(item)

    async def generate(self, instructions, context, schema, **options):
        key = enrichment.digest([instructions, context, schema.__name__, options])
        self.calls += 1
        self.record_calls += int(options.get("record_review", False))
        if not self.pending[key]:
            self.missing.append(key)
            raise ValueError("Unknown review request")
        item = self.pending[key].popleft()
        if "error" in item:
            raise provider.Unavailable()
        return schema.model_validate(item["response"])

    def verify(self):
        if self.missing or any(self.pending.values()):
            raise ValueError("Request or response manifest changed")


async def replay(case, capture, folder):
    model = RecordedModel(capture["trace"])
    ids = case.get("ids", [])
    records = case.get("records", {})
    steps = [research.Step.model_validate(s) for s in case.get("steps", [])]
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

    async def load(rid, passages):
        return read_capture(folder, rid, passages)

    groups = await hybrid.review(model, case.get("question", ""), steps, result, loader=load)
    model.verify()
    assessment.apply_reviews(steps, result, groups)
    row = dict(
        project=case["project"],
        skipped=case.get("skip", False),
        retrieved=ids,
        reviewed=list(records),
        selected=list(result.records),
        direct=result.direct,
        unavailable=result.warnings,
        record_calls=model.record_calls,
        calls=model.calls,
        assessments=[
            dict(target=i, **a.model_dump()) for i, s in enumerate(steps, 1) for a in s.assessments
        ],
    )
    for key, value in row.items():
        if value != capture[key]:
            raise ValueError(f"Replay changed {key} for {case['project']}")
    return row


async def evaluate(cases, extractions, reviews, plans, labels):
    runs = []
    for label in ("a", "b"):
        rows = []
        for path in sorted(cases.glob("case*.json")):
            case = json.loads(path.read_text())
            saved = json.loads((reviews / label / path.name).read_text())
            rows.append(await replay(case, saved, extractions / label))
        runs.append(rows)
    return compare_runs(*runs, plans, labels)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cases", "extractions", "reviews", "judgments", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    data = asyncio.run(
        evaluate(
            args.cases,
            args.extractions,
            args.reviews,
            read("research_replay"),
            json.loads(args.judgments.read_text()),
        )
    )
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
