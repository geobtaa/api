"""Offline verification of hybrid verdicts from frozen extraction and review captures."""

import argparse
import asyncio
import json
from collections import Counter, defaultdict, deque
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


async def replay(case, capture, folder, *, components=False):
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

    groups = await hybrid.review(
        model, case.get("question", ""), steps, result, loader=load, components=components
    )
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


def compare_tiers(runs, plans, labels):
    """Use the production partition. Keep every reviewed record in the denominator."""
    combined = compare_runs(*runs, plans, labels)
    tiers = {"recommendations": [], "leads": []}
    assignments = []
    for run in runs:
        by_id = {}
        split = {name: [] for name in tiers}
        for row in run:
            recommendations, leads = assessment.split_evidence(row["selected"], row["direct"])
            for name, ids in (("recommendations", recommendations), ("leads", leads)):
                split[name].append(dict(row, selected=ids))
            for rid in row["reviewed"]:
                by_id[row["project"], rid] = (
                    "recommendation"
                    if rid in recommendations
                    else "lead"
                    if rid in leads
                    else "excluded"
                )
        for name, rows in split.items():
            tiers[name].append(rows)
        assignments.append(by_id)
    left, right = assignments
    changes = Counter((a, right[key]) for key, a in left.items())
    scores = {}
    for name, pair in tiers.items():
        report = compare_runs(*pair, plans, labels)
        # Target decisions belong to the shared reviewer, before presentation.
        report.pop("targets")
        scores[name] = report
    return dict(
        combined=combined,
        **scores,
        tier_agreement=sum(a == right[k] for k, a in left.items()) / len(left) if left else None,
        transitions={f"{a} to {b}": count for (a, b), count in sorted(changes.items())},
    )


async def evaluate(cases, extractions, reviews, plans, labels, *, tiers=False, components=False):
    runs = []
    for label in ("a", "b"):
        rows = []
        for path in sorted(cases.glob("case*.json")):
            case = json.loads(path.read_text())
            saved = json.loads((reviews / label / path.name).read_text())
            rows.append(await replay(case, saved, extractions / label, components=components))
        runs.append(rows)
    if tiers:
        return compare_tiers(runs, plans, labels)
    return compare_runs(*runs, plans, labels)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cases", "extractions", "reviews", "judgments", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument(
        "--tiers", action="store_true", help="Also score recommendations and leads separately"
    )
    parser.add_argument(
        "--components", action="store_true", help="Replay component reviewer captures"
    )
    args = parser.parse_args()
    data = asyncio.run(
        evaluate(
            args.cases,
            args.extractions,
            args.reviews,
            read("research_replay"),
            json.loads(args.judgments.read_text()),
            tiers=args.tiers,
            components=args.components,
        )
    )
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
