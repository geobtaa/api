"""Validate fixtures, create randomized review packets, or score completed staff reviews."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import statistics
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

from app.services.conversation import catalog, external, service, sets
from app.services.conversation.provider import Provider

CASES = json.loads((Path(__file__).parents[1] / "tests/fixtures/research_v2.json").read_text())


ORIGINAL = ("v3", "v4", "v5", "v6", "v7")
COHORTS = (*ORIGINAL, "v8")


def project_prompts(cohort):
    root = Path(__file__).parents[1] / "tests/fixtures"
    versions = {"original50": ORIGINAL, "all": COHORTS}.get(cohort, (cohort,))
    prompts = []
    for version in versions:
        cases = json.loads((root / f"research_projects_{version}.json").read_text())
        if len(cases) != 10 or any(not p["follow_up"].strip() for p in cases):
            raise ValueError("Each cohort must have ten two-turn research projects")
        prompts.extend(cases)
    if len({case["question"] for case in prompts}) != len(prompts):
        raise ValueError("Duplicate project question")
    return prompts


async def collect(folder, *, projects=False, allow_external=False, cohort="v3"):
    folder.mkdir(exist_ok=False, parents=True)
    threads = [[q] for q in CASES["questions"]] + CASES["conversations"]
    if projects:
        prompts = project_prompts(cohort)
        threads = [[p["question"], p["follow_up"]] for p in prompts]
        (folder / "manifest.json").write_text(
            json.dumps(
                dict(
                    cohort=cohort,
                    signature=signature(prompts),
                    allow_external=allow_external,
                ),
                indent=2,
            )
        )
    rankings = []
    for number, thread in enumerate(threads):
        history = []
        params = ""
        state = None
        for step, message in enumerate(thread):
            first = None
            started = time.monotonic()

            async def emit(name, payload, started=started):
                nonlocal first
                if name == "local" or (projects and name == "checking" and first is None):
                    first = time.monotonic() - started

            turn = service.Turn(
                message=message,
                mode="ask",
                allow_external=allow_external,
                history=history,
                search_params=params,
                research=state,
            )
            answer = await service.respond(
                turn, [], Provider(backfill=True), visitor="evaluation", emit=emit
            )
            if projects:
                await external.supplement(answer, turn, emit)
                if step == 0 and os.getenv("CONVERSATION_EVALUATION_ENABLED") == "true":
                    from scripts.benchmark_retrieval import live_row

                    name = prompts[number]["project"]
                    rankings.append(live_row(name, answer.model_dump(exclude={"usage"})))
            elapsed = time.monotonic() - started
            pairs = [(k, v) for k, v in answer.search_params if k != "research_set"]
            key = dict(answer.search_params).get("research_set")
            if projects and answer.total_count is None:
                base, count = [], 0
            else:
                base, count = await catalog.search_ids(pairs, 30)
            rank = await sets.resolve("evaluation", key, dict(pairs).get("q", "")) if key else base
            if key and answer.total_count == 0:
                rank = []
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
            if projects:
                review.update(
                    grade=None,
                    assessment="",
                    failure_stage=None,
                    status=answer.status,
                    method=answer.method,
                    compatibility=answer.compatibility,
                    steps=[s.model_dump() for s in answer.steps],
                    sources=[s.model_dump() for s in answer.external_sources],
                    note=answer.search_note,
                    visual=answer.visual_answer,
                    previews=[s.model_dump(exclude={"preview"}) for s in answer.visual_matches],
                    seconds=elapsed,
                    usage=answer.usage.model_dump(),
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
    if rankings:
        (folder / "rankings.json").write_text(json.dumps(rankings, indent=2))
        if cohort == "all":
            # The frozen judgment pool predates the sixth cohort.
            original = project_prompts("original50")
            (folder / "rankings-original50.json").write_text(
                json.dumps(rankings[: len(original)], indent=2)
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


GRADES = ("Strong", "Partial", "Miss")
FAILURES = ("planning", "geography", "time", "retrieval", "review", "answer", "coverage", "unknown")


def signature(projects):
    # Only the two prompts are comparable across versions. Never feed judgments to the planner.
    pairs = [(p["question"], p["follow_up"]) for p in projects]
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=False).encode()).hexdigest()


def summarize_projects(rows, baseline=()):
    """Initial judgments alone determine grades. Compare only identical prompt pairs."""

    def identity(row):
        return row["question"], row["follow_up"]

    previous = {identity(p): p["grade"] for p in baseline}
    if not rows or len({identity(p) for p in rows}) != len(rows) or len(previous) != len(baseline):
        raise ValueError("Empty or duplicate project")
    changes = Counter()
    grades = Counter()
    stages = Counter()
    costs = []
    seconds = []
    probes = []
    followups = Counter()
    checks = 0
    questions = 0
    cited_again = 0
    cited_first = 0
    for p in rows:
        grade = p["grade"]
        if (
            grade not in GRADES
            or not p["assessment"].strip()
            or not p["follow_up_assessment"].strip()
        ):
            raise ValueError("Judge the initial answer and follow-up independently")
        grades[grade] += 1
        old = previous.get(identity(p))
        if old is not None:
            delta = GRADES.index(old) - GRADES.index(grade)
            changes["improved" if delta > 0 else "declined" if delta < 0 else "unchanged"] += 1
        stage = p.get("failure_stage") or "unknown"
        if stage not in FAILURES:
            raise ValueError("Invalid failure stage")
        if grade != "Strong":
            stages[stage] += 1
        a, b = p["turns"]
        if (a["question"], b["question"]) != identity(p):
            raise ValueError("Turn mismatch")
        followups[b["status"]] += 1
        questions += int(b["status"] == "clarify" or b.get("answer", "").rstrip().endswith("?"))
        first_ids = {r["id"] for r in a.get("citations", [])}
        if first_ids:
            cited_first += 1
            cited_again += int(any(c["id"] in first_ids for c in b.get("citations", [])))
        checks += int(bool(a.get("compatibility")))
        for turn in (a, b):
            costs.append(turn["usage"]["cost_nanodollars"])
            seconds.append(turn["events"]["final"])
            probes.extend(probe for step in turn["steps"] for probe in step.get("probes", []))
    if sum(changes.values()) != len(previous):
        raise ValueError("Baseline prompt mismatch")
    return dict(
        projects=len(rows),
        signature=signature(rows),
        grades=dict(grades),
        usable=grades["Strong"] + grades["Partial"],
        paired=dict(changes),
        gaps=dict(stages),
        follow_up_status=dict(followups),
        follow_up_questions=questions,
        first_answers_with_checks=checks,
        first_answers_with_citations=cited_first,
        follow_ups_reusing_citations=cited_again,
        turns=len(costs),
        usd=sum(costs) / 1e9,
        median_seconds=statistics.median(seconds),
        p95_seconds=sorted(seconds)[math.ceil(len(seconds) * 0.95) - 1],
        operations=dict(Counter(p["operation"] for p in probes)),
        zero_candidate_searches=sum(p["candidates"] == 0 for p in probes),
    )


def read_projects(path):
    """Accept exported pilot transcripts or a completed offline collection."""
    if path.is_file():
        rows = json.loads(path.read_text())["projects"]
    else:
        manifest = json.loads((path / "manifest.json").read_text())
        cases = project_prompts(manifest["cohort"])
        if manifest["cohort"] == "all" and signature(cases) != manifest["signature"]:
            # The previous collector used "all" for v3 through v7. Require the exact digest.
            cases = project_prompts("original50")
        if signature(cases) != manifest["signature"]:
            raise ValueError("Fixture changed since collection")
        rows = []
        for number, case in enumerate(cases):
            turns = []
            for i, key in enumerate(("question", "follow_up")):
                turn = json.loads((path / f"{number:03}-{i}.review.json").read_text())
                if turn["question"] != [case["question"], case["follow_up"]][: i + 1]:
                    raise ValueError("Project mismatch")
                turns.append(dict(turn, question=case[key], events={"final": turn["seconds"]}))
            a, b = turns
            rows.append(
                dict(
                    **case,
                    grade=a["grade"],
                    assessment=a["assessment"],
                    failure_stage=a.get("failure_stage"),
                    follow_up_assessment=b["assessment"],
                    turns=turns,
                )
            )
    allowed = {(p["question"], p["follow_up"]) for p in project_prompts("all")}
    if any((p["question"], p["follow_up"]) not in allowed for p in rows):
        raise ValueError("Unknown project prompts")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    opt = parser.add_mutually_exclusive_group()
    opt.add_argument("--collect", type=Path)
    opt.add_argument("--score-projects", type=Path, help="Summarize independently graded projects")
    parser.add_argument(
        "--baseline", type=Path, help="Compare identical prompt pairs from a previous review"
    )
    opt.add_argument("--score", type=Path)
    opt.add_argument("--projects", type=Path, help="Collect student projects for manual review")
    parser.add_argument(
        "--allow-external", action="store_true", help="Enable official lookups for --projects"
    )
    parser.add_argument(
        "--cohort",
        choices=[*COHORTS, "original50", "all"],
        help="Choose a project set. Defaults to the original v3 set.",
    )
    args = parser.parse_args()
    assert len(set(CASES["questions"])) == 100
    assert len(CASES["conversations"]) == 30
    print("Validated 100 questions and 30 conversations")
    print(f"Validated {len(project_prompts('all'))} research projects")
    if args.baseline and not args.score_projects:
        parser.error("--baseline requires --score-projects")
    if args.score_projects:
        print(
            json.dumps(
                summarize_projects(
                    read_projects(args.score_projects),
                    read_projects(args.baseline) if args.baseline else [],
                ),
                indent=2,
            )
        )
    if args.cohort and not args.projects:
        parser.error("--cohort requires --projects")
    if args.allow_external and not args.projects:
        parser.error("--allow-external requires --projects")
    if args.projects:
        asyncio.run(
            collect(
                args.projects,
                projects=True,
                allow_external=args.allow_external,
                cohort=args.cohort or "v3",
            )
        )
    if args.collect:
        asyncio.run(collect(args.collect))
    if args.score and not score(args.score):
        raise SystemExit("Pilot gates unmet")
