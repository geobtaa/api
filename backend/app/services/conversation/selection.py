"""Rank vetted records per source need before spending the shared review budget."""

import asyncio
import logging
import os
import re
from collections import defaultdict
from itertools import zip_longest

from . import enrichment, geography, inspection
from .provider import MAX_RECORD_REVIEWS, review_limit

log = logging.getLogger(__name__)


def merge(groups, limit):
    return list(dict.fromkeys(rid for row in zip_longest(*groups) for rid in row if rid))[:limit]


def similarity(texts):
    vectors = enrichment.vectors(texts)
    return [sum(a * b for a, b in zip(v, vectors[0], strict=True)) for v in vectors[1:]]


def tokens(text):
    return inspection.terms(text) - {
        "dataset",
        "layer",
        "record",
        "year",
        "source",
        "location",
        "area",
    }


def relevance(row, need, area):
    # A match on the place alone cannot establish topical relevance.
    location = tokens(" ".join([area.name, area.parent])) if area else set()
    title = tokens(row.get("dct_title_s", "")) - location
    headings = (
        tokens(row.get("dct_subject_sm", "") + " " + row.get("dct_alternative_sm", "")) - location
    )
    content = tokens(" ".join(row.values())) - location
    wanted = tokens(need.label + " " + need.term) - location
    score = 0
    if wanted:
        score = (len(wanted & title) + len(wanted & content) + 0.5 * len(wanted & headings)) / len(
            wanted
        )
    if area and geography.contains(row.get("dct_title_s", ""), area.name):
        score += 0.25
    if need.first or need.last:
        years = [
            int(y)
            for y in re.findall(
                r"\b\d{4}\b", row.get("dct_temporal_sm", "") + " " + row.get("dct_title_s", "")
            )
        ]
        if any((need.first or 1) <= y <= (need.last or 9999) for y in years):
            score += 0.45
    return score


async def rank(attempts, need, area):
    rows = {}
    scores = defaultdict(float)
    for part in attempts:
        for i, rid in enumerate(part.ids):
            if rid not in part.records:
                continue
            scores[rid] += 1 / (4 + i)
            rows.setdefault(rid, {}).update(part.records[rid])
    for rid, row in rows.items():
        scores[rid] += relevance(row, need, area)
    # Bound CPU work independently of the number of alternate terms.
    ids = sorted(rows, key=scores.get, reverse=True)[:60]
    if ids and os.getenv("CONVERSATION_MODEL_DIR"):
        texts = [need.label + " " + need.term]
        texts.extend(
            " ".join(
                rows[rid].get(k, "")[:240]
                for k in ("dct_title_s", "dct_subject_sm", "dct_description_sm", "dct_temporal_sm")
            )[:520]
            for rid in ids
        )
        try:
            similarities = await asyncio.to_thread(similarity, texts)
            for rid, value in zip(ids, similarities, strict=True):
                scores[rid] += value * 2
        except Exception as exc:
            log.warning("Local evidence ranking unavailable: %s", type(exc).__name__)
    ids.sort(key=lambda rid: ("coverage_note" in rows[rid], -scores[rid]))
    # Avoid spending the review window on repeated copies of one edition.
    # Use repeats to fill remaining slots after distinct dates and formats.
    seen = set()
    unique, repeats = [], []
    for rid in ids:
        row = rows[rid]
        key = edition(row)
        (repeats if key[0] and key in seen else unique).append(rid)
        seen.add(key)
    ordered = sorted(unique + repeats, key=lambda rid: "coverage_note" in rows[rid])
    return ordered[:30], rows


RERANK_WINDOW = 12


def edition(row):
    """A copy of the same title, year and material should not dominate review."""
    return tuple(
        " ".join(re.findall(r"\w+", row.get(k, "").casefold()))
        for k in (
            "dct_title_s",
            "dct_temporal_sm",
            "dct_issued_s",
            "gbl_indexYear_im",
            "dct_format_s",
            "gbl_resourceClass_sm",
        )
    )


def evidence_score(row, need, area):
    """Favor a specific subject in one field over scattered matches in a long record."""
    location = tokens(f"{area.name} {area.parent}") if area else set()
    words = tokens(need.term) - location
    words = {word for word in words if not word.isdecimal()}
    if not words:
        return 0.0
    scores = []
    for field, text in row.items():
        if field in {"dct_title_s", "dct_subject_sm", "dct_alternative_sm"}:
            weight = 1.0
        elif field == "dct_description_sm" or field.startswith(("field ·", "document ·")):
            weight = 0.85
        else:
            continue
        for piece in re.split(r"[;\n]|(?<=[.!?])\s+", text):
            overlap = words & tokens(piece)
            scores.append(weight * (len(overlap) / len(words)) ** 2)
    return max(scores, default=0.0)


def review_order(ids, rankings, records, jobs):
    """Rerank in the existing shortlist. Never borrow eligibility from another target."""
    if len(ids) <= MAX_RECORD_REVIEWS:
        return ids
    window = ids[:RERANK_WINDOW]
    queues = []
    for group, (need, area) in zip(rankings, jobs, strict=True):
        ranked = [rid for rid in window if rid in group]
        strength = {
            rid: evidence_score(records[rid], need, area) + 1 / (2 + group.index(rid))
            for rid in ranked
        }
        queues.append((ranked, strength))
    picked = []
    seen = set()
    # One slot per active need and area in each round. Prefer another edition
    # when available, but keep a repeated title if it is the only close match.
    for _ in range(MAX_RECORD_REVIEWS):
        for ranked, strength in queues:
            remaining = [rid for rid in ranked if rid not in picked]
            if not remaining:
                continue
            best = min(
                remaining,
                key=lambda rid: (
                    "coverage_note" in records[rid],
                    -strength[rid] + (0.5 if edition(records[rid]) in seen else 0),
                ),
            )
            picked.append(best)
            seen.add(edition(records[best]))
            if len(picked) == MAX_RECORD_REVIEWS:
                return picked + [rid for rid in ids if rid not in picked]
    return picked + [rid for rid in ids if rid not in picked]


def extend_reviews(ids, rankings, records, jobs, direct, limit):
    """Spend extra slots on distinct editions with topical evidence, across needs."""
    picked = ids[:MAX_RECORD_REVIEWS]
    seen = {edition(records[rid]) for rid in picked}
    queues = []
    for i, (need, area) in enumerate(jobs):
        strength = {}
        for rank_no, rid in enumerate(rankings[i]):
            row = records[rid]
            if rid in picked or "coverage_note" in row:
                continue
            score = evidence_score(row, need, area)
            if score or rid in direct[i]:
                strength[rid] = score + (rid in direct[i]) + 1 / (rank_no + 1)
        queues.append(sorted(strength, key=strength.get, reverse=True))

    # Serve the least represented targets first, preserving plan order on ties.
    for _ in range(limit - MAX_RECORD_REVIEWS):
        order = sorted(range(len(jobs)), key=lambda i: len(set(picked) & set(rankings[i])))
        for i in order:
            rid = next((r for r in queues[i] if edition(records[r]) not in seen), None)
            if rid:
                picked.append(rid)
                seen.add(edition(records[rid]))
                break
        else:
            break
    return picked


async def select(result, attempts, jobs, *, supplements=()):
    rankings = []
    records = {}
    for parts, (need, area) in zip(attempts, jobs, strict=True):
        ids, rows = await rank(parts, need, area)
        rankings.append(ids)
        records.update(rows)
    # A record found in a different branch cannot stand in for a missing component.
    result.ids = review_order(merge(rankings, 30), rankings, records, jobs)
    review = result.ids[:MAX_RECORD_REVIEWS]
    if review_limit() > MAX_RECORD_REVIEWS:
        direct = [{rid for part in parts for rid in part.direct} for parts in attempts]
        for i, extra in enumerate(supplements):
            if extra is None:
                continue
            result.warnings.extend(w for w in extra.warnings if w not in result.warnings)
            # Only add vetted records from the same search branch.
            direct[i].update(extra.direct)
            rankings[i] = list(dict.fromkeys(rankings[i] + extra.ids[:30]))
            for rid in extra.ids[:30]:
                records.setdefault(rid, extra.records[rid])
        review = extend_reviews(result.ids, rankings, records, jobs, direct, review_limit())
        if any(rid not in result.ids for rid in review):
            result.filtered = True
        result.ids = list(dict.fromkeys(review + result.ids))[:30]
    result.records = {rid: records[rid] for rid in review}
    result.candidates = [[rid for rid in group if rid in result.records] for group in rankings]
    result.images = [image for image in result.images if image.id in result.ids]
    result.fields = [field for field in result.fields if field.id in result.ids]
    if result.filtered:
        result.total = len(result.ids)
