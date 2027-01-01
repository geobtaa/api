"""Replay fixed research plans without an answer model. Score against a separate judgment pool."""

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures"


def read(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


class LocalOnly:
    async def generate(self, instructions, context, schema):
        from app.services.conversation import investigation

        if schema is not investigation.Decisions:
            raise AssertionError("The replay must not plan or generate answers")
        return schema(calls=[])

    async def embed(self, *args):
        from app.services.conversation.provider import Unavailable

        raise Unavailable


async def replay():
    from app.services.conversation import investigation, research

    rows = []
    for case in read("research_replay"):
        if case["skip"]:
            rows.append(dict(project=case["project"], retrieved=[], reviewed=[], skipped=True))
            continue
        proposal = SimpleNamespace(
            needs=[research.Target.model_validate(n) for n in case["needs"]],
            areas=[research.Area.model_validate(a) for a in case["areas"]],
            time_role=case["time_role"],
            preferred=[],
            relation=None,
            alternatives=[],
            goal="",
        )
        result, _, steps = await investigation.investigate(
            [tuple(pair) for pair in case["pairs"]],
            [],
            proposal,
            case["visual"],
            LocalOnly(),
            "",
            None,
        )
        rows.append(
            dict(
                project=case["project"],
                retrieved=result.ids,
                reviewed=list(result.records),
                probes=sum(len(s.probes) for s in steps),
                unavailable=result.warnings,
            )
        )
    return rows


STAGES = ("retrieved", "reviewed", "selected", "presented")


def live_row(project, reply):
    """Extract stage IDs and record decisions without carrying catalog text."""
    trace = reply.get("retrieval")
    if not trace and reply.get("steps"):
        raise ValueError("Enable CONVERSATION_EVALUATION_ENABLED for the evaluation process")
    return dict(
        project=project,
        retrieved=trace["retrieved"] if trace else [],
        reviewed=trace["reviewed"] if trace else [],
        selected=trace["selected"] if trace else [],
        assessments=[
            dict(target=n, id=a["id"], fit=a["fit"], reason=a["reason"], origin=a["origin"])
            for n, step in enumerate(reply.get("steps", []), 1)
            for a in step.get("assessments", [])
        ],
        semantic_ids=trace.get("semantic_ids", []) if trace else [],
        presented=list(
            dict.fromkeys(
                row["id"] for group in ("citations", "visual_matches") for row in reply[group]
            )
        ),
        skipped=not trace,
        unavailable=reply.get("unavailable", []),
    )


def keyed(rows):
    index = {r["project"]: r for r in rows}
    if len(index) != len(rows):
        raise ValueError("Duplicate project")
    return index


def score(rows, plans, judgments):
    """Compute known-item recall. Missing judgments are unknown, never negative labels."""
    projects = keyed(plans)
    runs = keyed(rows)
    labels = keyed(judgments)
    if not projects or runs.keys() != projects.keys() or labels.keys() - projects.keys():
        raise ValueError("Project manifest mismatch")
    stages = [s for s in STAGES if any(s in r for r in rows)]
    if not stages:
        raise ValueError("Missing rankings")
    details = []
    for name in projects:
        case = runs[name]
        records = labels.get(name, {}).get("records", [])
        grades = {r["id"]: r["grade"] for r in records}
        if len(grades) != len(records) or any(g not in range(4) for g in grades.values()):
            raise ValueError(f"Invalid judgments for {name}")
        good = {rid for rid, g in grades.items() if g >= 2}
        detail = dict(
            project=name,
            known=len(good),
            skipped=bool(case.get("skipped")),
            unavailable=case.get("unavailable", []),
        )
        for stage in stages:
            ids = case.get(stage)
            if (
                not isinstance(ids, list)
                or not all(isinstance(i, str) and i for i in ids)
                or len(ids) != len(set(ids))
            ):
                raise ValueError(f"Missing or duplicate {stage} IDs for {name}")
            if stage == "reviewed" and "retrieved" in case and set(ids) - set(case["retrieved"]):
                raise ValueError(f"Reviewed outside retrieval for {name}")
            if stage == "selected" and "reviewed" in case and set(ids) - set(case["reviewed"]):
                raise ValueError(f"Selected outside review for {name}")
            hits = [i for i, rid in enumerate(ids, 1) if rid in good]
            detail[stage] = dict(
                first=hits[0] if hits else None,
                found=len(hits),
                unjudged=len(set(ids) - grades.keys()),
                count=len(ids),
            )
        details.append(detail)
    eligible = [r for r in details if r["known"]]
    n = len(eligible)
    total = sum(r["known"] for r in eligible)
    summary = {}
    for stage in stages:
        hits = [r[stage] for r in eligible]
        found = sum(x["found"] for x in hits)
        first = [x["first"] for x in hits if x["first"]]
        summary[stage] = dict(
            projects_hit=len(first),
            first_place=first.count(1),
            records_found=found,
            recall=round(found / total, 4) if total else None,
            mrr=round(sum(1 / rank for rank in first) / n, 4) if n else None,
            unjudged=sum(r[stage]["unjudged"] for r in details),
            returned=sum(r[stage]["count"] for r in details),
        )
    return dict(
        projects=len(details),
        known_projects=n,
        known_records=total,
        skipped=sum(r["skipped"] for r in details),
        degraded=sum(bool(r["unavailable"]) for r in details),
        stages=summary,
        details=details,
    )


def compare(current, baseline):
    if current["stages"].keys() != baseline["stages"].keys():
        raise ValueError("Stage mismatch")
    delta = {}
    for stage in current["stages"]:
        gained = []
        lost = []
        for now, old in zip(current["details"], baseline["details"], strict=True):
            if bool(now[stage]["first"]) != bool(old[stage]["first"]):
                (gained if now[stage]["first"] else lost).append(now["project"])
        delta[stage] = dict(gained=gained, lost=lost)
    return dict(baseline=baseline, current=current, changes=delta)


async def collect():
    from app.elasticsearch import close_elasticsearch

    try:
        return await replay()
    finally:
        await close_elasticsearch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--collect", type=Path, help="Create rankings using the local catalog")
    mode.add_argument("--score", type=Path, help="Score saved rankings offline")
    parser.add_argument(
        "--baseline", type=Path, help="Compare to saved rankings with identical stages"
    )
    args = parser.parse_args()
    if args.collect:
        if args.baseline:
            parser.error("--baseline requires --score")
        if args.collect.exists():
            parser.error("Choose a new filename for --collect")
        rankings = asyncio.run(collect())
        with args.collect.open("x") as out:
            json.dump(rankings, out, indent=2)
        return
    plans = read("research_replay")
    judgments = read("research_relevance")

    def evaluate(path):
        return score(json.loads(path.read_text()), plans, judgments)

    current = evaluate(args.score)
    print(
        json.dumps(
            compare(current, evaluate(args.baseline)) if args.baseline else current, indent=2
        )
    )


if __name__ == "__main__":
    main()
