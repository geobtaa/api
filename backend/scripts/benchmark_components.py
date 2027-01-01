"""Offline comparisons on archived, validated record decisions before component recovery."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from app.services.conversation import assessment, research
from scripts.benchmark_retrieval import keyed, read, score

POLICIES = {
    "baseline": (False, False, False),
    "components": (True, False, False),
    "wording": (False, True, False),
    "malformed_only": (False, False, True),
    "combined": (True, True, True),
}


def replay(case, row, policy):
    components, wording, malformed_only = POLICIES[policy]
    steps = [research.Step.model_validate(s) for s in case.get("steps", [])]
    records = case.get("records", {})
    if row["reviewed"] != list(records) or row["retrieved"] != case.get("ids", []):
        raise ValueError("Rankings changed")
    groups = {rid: {} for rid in records}
    for value in row["assessments"]:
        check = research.RecordAssessment.model_validate(value)
        i = value["target"] - 1
        rid = check.id
        if check.repair or i not in range(len(steps)) or i in groups[rid]:
            raise ValueError("Expected one pre-recovery decision per record and target")
        if check.excerpt and check.excerpt not in records[rid].get(check.field, ""):
            raise ValueError("Evidence changed")
        # Old archives retained only the first rejection code. Restoring it
        # is enough to measure eligibility, never to reconstruct a lost quote.
        if (
            malformed_only
            and check.rechecked_from
            and check.rechecked_from not in assessment.REPAIRABLE
        ):
            check = assessment.outcome(
                rid, records[rid], "rejected", check.rechecked_from, origin="system"
            )
        if check.reason == "background" and check.origin == "validation":
            # The old validator lost the specific gap and the proposed phrases.
            # Only the surviving quote can serve as evidence in this replay.
            check = check.model_copy(
                update=dict(reason="component_unverified", validation_issue="legacy_unknown")
            )
        groups[rid][i] = assessment.recover_component(
            check, steps[i], components=components, wording=wording
        )
    result = SimpleNamespace(records=records, warnings=[], images=[], fields=[])
    assessment.apply_reviews(steps, result, list(groups.values()))
    replayed = dict(
        project=row["project"],
        skipped=row.get("skipped", False),
        reviewed=row["reviewed"],
        retrieved=row["retrieved"],
        selected=list(result.records),
        direct=result.direct,
        assessments=[
            dict(target=n, **a.model_dump()) for n, s in enumerate(steps, 1) for a in s.assessments
        ],
    )
    if policy == "baseline" and (
        replayed["selected"] != row["selected"] or set(result.direct) != set(row["direct"])
    ):
        raise ValueError("Baseline selection changed")
    return replayed


def evaluate(cases, rows, plans, judgments):
    cases = keyed(cases)
    if cases.keys() != keyed(rows).keys():
        raise ValueError("Case manifest mismatch")
    known = {(j["project"], r["id"]) for j in judgments for r in j["records"]}
    summary = {}
    for policy in POLICIES:
        run = [replay(cases[r["project"]], r, policy) for r in rows]
        result = score(run, plans, judgments)
        selected = {(r["project"], i) for r in run for i in r["selected"]}
        judged = len(selected & known)
        useful = result["stages"]["selected"]["records_found"]
        total = result["known_records"]
        summary[policy] = dict(
            precision=useful / judged if judged else None,
            recall=useful / total if total else None,
            pooled_f1=2 * useful / (judged + total) if judged + total else None,
            weak=judged - useful,
            scores=result,
            rankings=run,
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder with case*.json and single*.json files")
    parser.add_argument("judgments", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    def load(prefix):
        return [json.loads(p.read_text()) for p in sorted(args.folder.glob(prefix + "*.json"))]

    report = evaluate(
        load("case"),
        load("single"),
        read("research_replay"),
        json.loads(args.judgments.read_text()),
    )
    with args.output.open("x") as f:
        json.dump(report, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
