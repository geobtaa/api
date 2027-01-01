"""Compare two independent review captures on identical project and record packets."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.services.conversation.assessment import packet
from scripts.benchmark_components import replay
from scripts.benchmark_retrieval import keyed, read, score


def ratio(n, d):
    return n / d if d else None


def decisions(rows):
    index = {}
    for row in rows:
        if "reviewed" in row and set(row["reviewed"]) != {
            check["id"] for check in row["assessments"]
        }:
            raise ValueError("Missing record decisions")
        for check in row["assessments"]:
            key = row["project"], check["id"], check["target"]
            if key in index:
                raise ValueError("Duplicate target decision")
            index[key] = check
    return index


def raw_decisions(case, calls):
    """Rebind first-pass model responses to the original source text."""
    checks = []
    seen = set()
    for call in calls:
        if call["retry"]:
            continue
        rid = call["id"]
        if rid in seen:
            raise ValueError("Duplicate initial review")
        seen.add(rid)
        passages = packet(case["records"][rid])
        for d in call["decisions"]:
            field, text = passages.get(d["passage"], (None, None))
            checks.append(
                dict(
                    id=rid,
                    target=d["target"],
                    fit=d["fit"],
                    reason=d["reason"],
                    field=field,
                    excerpt=text,
                )
            )
    if seen != case["records"].keys():
        raise ValueError("Incomplete raw capture")
    return decisions([dict(project=case["project"], assessments=checks)])


def compare_decisions(left, right):
    """Classify changes by the exact cited field and text, including missing quotes."""
    if left.keys() != right.keys():
        raise ValueError("Target manifest mismatch")
    changes = []
    passages = Counter()
    flips = Counter()
    transitions = Counter()
    for key in sorted(left):
        a, b = left[key], right[key]
        if not a.get("excerpt") or not b.get("excerpt"):
            passage = "unavailable"
        elif (a["field"], a["excerpt"]) == (b["field"], b["excerpt"]):
            passage = "same"
        else:
            passage = "different"
        passages[passage] += 1
        transitions[a["fit"], b["fit"]] += 1
        accepted = {"supported", "partial"}
        flip = (a["fit"] in accepted) != (b["fit"] in accepted)
        if flip:
            flips[passage] += 1
        if a["fit"] != b["fit"] or passage == "different":
            changes.append(
                dict(
                    project=key[0],
                    id=key[1],
                    target=key[2],
                    passage=passage,
                    eligibility_changed=flip,
                    before=a,
                    after=b,
                )
            )
    return dict(
        decisions=len(left),
        passage_counts=dict(passages),
        same_passage_rate=ratio(passages["same"], passages["same"] + passages["different"]),
        eligibility_changes=dict(flips),
        eligibility_agreement=ratio(len(left) - sum(flips.values()), len(left)),
        fit_agreement=ratio(sum(n for (a, b), n in transitions.items() if a == b), len(left)),
        transitions={f"{a} to {b}": v for (a, b), v in sorted(transitions.items())},
        changes=changes,
    )


def selected(rows):
    return {(r["project"], rid) for r in rows for rid in r["selected"]}


def metrics(rows, plans, labels):
    result = score(rows, plans, labels)
    stage = result["stages"]["selected"]
    tp = stage["records_found"]
    total = stage["returned"] - stage["unjudged"]
    hits = [row["project"] for row in result["details"] if row["selected"]["found"]]
    return dict(
        precision=ratio(tp, total),
        recall=ratio(tp, result["known_records"]),
        pooled_f1=ratio(2 * tp, total + result["known_records"]),
        project_coverage=ratio(len(hits), result["known_projects"]),
        projects_hit=hits,
        known_projects=result["known_projects"],
        useful=tp,
        weak=total - tp,
        unjudged=stage["unjudged"],
        returned=stage["returned"],
        facts=dict(Counter(d["fact"] for d in decisions(rows).values() if d.get("fact"))),
    )


def compare_runs(left, right, plans, labels):
    a, b = selected(left), selected(right)
    good = {(j["project"], r["id"]) for j in labels for r in j["records"] if r["grade"] >= 2}
    before, after = metrics(left, plans, labels), metrics(right, plans, labels)

    def ids(rows):
        return {(r["project"], i) for r in rows for i in r["reviewed"]}

    candidates = ids(left)
    if candidates != ids(right):
        raise ValueError("Candidate manifest mismatch")
    return dict(
        before=before,
        after=after,
        reviewed=len(candidates),
        record_agreement=ratio(len(candidates) - len(a ^ b), len(candidates)),
        selected_jaccard=ratio(len(a & b), len(a | b)),
        useful_jaccard=ratio(len(a & b & good), len((a | b) & good)),
        useful_gained=sorted((b - a) & good),
        useful_lost=sorted((a - b) & good),
        stable_projects=sorted(set(before["projects_hit"]) & set(after["projects_hit"])),
        targets=compare_decisions(decisions(left), decisions(right)),
    )


def evaluate(cases_a, rows_a, cases_b, rows_b, plans, labels):
    cases = keyed(cases_a)
    if cases != keyed(cases_b) or cases.keys() != keyed(plans).keys():
        raise ValueError("Evidence or project manifest changed")
    # JSON object equality ignores field order. Passage numbers depend on it.
    for other in cases_b:
        rows = cases[other["project"]].get("records", {})
        for rid, fields in other.get("records", {}).items():
            if list(rows[rid]) != list(fields):
                raise ValueError("Passage order changed")
    versions = {}
    for name in ("baseline", "deterministic", "experimental_headings"):
        pair = []
        for rows in (rows_a, rows_b):
            run = [
                replay(
                    cases[r["project"]],
                    r,
                    "combined",
                    facts=name != "baseline",
                    headings=name == "experimental_headings",
                )
                for r in rows
            ]
            pair.append(run)
        versions[name] = compare_runs(*pair, plans, labels)
        versions[name]["rankings"] = pair
    return versions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "second", "judgments", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()

    def load(folder, prefix):
        return [json.loads(f.read_text()) for f in sorted(folder.glob(prefix + "*.json"))]

    report = evaluate(
        load(args.first, "case"),
        load(args.first, "single"),
        load(args.second, "case"),
        load(args.second, "single"),
        read("research_replay"),
        json.loads(args.judgments.read_text()),
    )
    with args.output.open("x") as stream:
        json.dump(report, stream, ensure_ascii=False)


if __name__ == "__main__":
    main()
