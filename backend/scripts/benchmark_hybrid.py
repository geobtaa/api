"""Offline verification of hybrid verdicts from frozen extraction and review captures."""

import argparse
import asyncio
import json
from collections import Counter, defaultdict, deque
from pathlib import Path

from app.services.conversation import assessment, enrichment, hybrid, provider, research
from scripts.benchmark_consistency import compare_runs, decisions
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


async def replay(case, capture, folder, *, components=False, step_review=False, scope=False):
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
        model,
        case.get("question", ""),
        steps,
        result,
        loader=load,
        components=components,
        step_review=step_review,
        scope=scope,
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


def compare_steps(runs, judgments):
    """Score each need separately on the complete, reviewed candidate pool."""
    first, second = (decisions(run) for run in runs)
    grades = {}
    for item in judgments:
        key = item["project"], item["id"], item["target"]
        grade = item["grade"]
        if key in grades or type(grade) is not int or grade not in range(4):
            raise ValueError("Duplicate or invalid step judgment")
        grades[key] = grade
    if first.keys() != second.keys() or grades.keys() != first.keys():
        raise ValueError("Step judgment manifest mismatch")

    def group(key):
        project, _, target = key
        return json.dumps([project, target])

    labels = defaultdict(list)
    for key, grade in grades.items():
        labels[group(key)].append(dict(id=key[1], grade=grade))

    def rows(index):
        by_step = {}
        for key, check in index.items():
            name = group(key)
            row = by_step.setdefault(
                name, dict(project=name, reviewed=[], assessments=[], selected=[], direct=[])
            )
            row["reviewed"].append(check["id"])
            row["assessments"].append(check)
            if check["fit"] in {"supported", "partial"}:
                row["selected"].append(check["id"])
            if check["fit"] == "supported":
                row["direct"].append(check["id"])
        return list(by_step.values())

    plans = [dict(project=name, records=records) for name, records in labels.items()]
    report = compare_tiers([rows(first), rows(second)], plans, plans)
    report["by_grade"] = {}
    for grade in range(4):
        keys = {k for k, v in grades.items() if v == grade}
        a, b = [
            {k for k in keys if index[k]["fit"] in {"supported", "partial"}}
            for index in (first, second)
        ]
        report["by_grade"][str(grade)] = dict(
            pairs=len(keys),
            first=len(a),
            second=len(b),
            both=len(a & b),
            flips=len(a ^ b),
            missed_both=len(keys - (a | b)),
        )
    return report


async def evaluate(
    cases,
    extractions,
    reviews,
    plans,
    labels,
    *,
    tiers=False,
    components=False,
    step_review=False,
    scope=False,
    step_judgments=None,
):
    runs = []
    for label in ("a", "b"):
        rows = []
        for path in sorted(cases.glob("case*.json")):
            case = json.loads(path.read_text())
            saved = json.loads((reviews / label / path.name).read_text())
            rows.append(
                await replay(
                    case,
                    saved,
                    extractions / label,
                    components=components,
                    step_review=step_review,
                    scope=scope,
                )
            )
        runs.append(rows)
    report = compare_tiers(runs, plans, labels) if tiers else compare_runs(*runs, plans, labels)
    if step_judgments is not None:
        report["steps"] = compare_steps(runs, step_judgments)
    return report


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
    parser.add_argument("--step-review", action="store_true", help="Replay the step check")
    parser.add_argument("--step-judgments", type=Path, help="Grade each reviewed record per need")
    parser.add_argument(
        "--scope", action="store_true", help="Replay geographic and temporal checks"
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
            step_review=args.step_review,
            scope=args.scope,
            step_judgments=json.loads(args.step_judgments.read_text())
            if args.step_judgments
            else None,
        )
    )
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
