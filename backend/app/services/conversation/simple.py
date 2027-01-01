"""Plan once and return ranked public catalog records."""

import re
from dataclasses import dataclass, field
from datetime import date
from itertools import zip_longest
from urllib.parse import quote, urlencode

from . import catalog, geography, investigation, research, service

LIMIT = 10
FILTER_NOTICE = "To limit results by date, type, format or access, use Edit filters."


@dataclass
class Plan:
    pairs: catalog.Pairs
    needs: list[research.SearchTerm] = field(default_factory=list)
    areas: list[research.Area] = field(default_factory=list)
    time_role: research.TimeRole = "unspecified"
    selected: list[str] = field(default_factory=list)
    stated_years: set[int] = field(default_factory=set)
    show_filter_notice: bool = False


def reply(model, plan, status, message=None, *, discovery=None):
    return service.Reply(
        status=status,
        message=message,
        search_url="/search?" + urlencode(plan.pairs),
        search_params=plan.pairs,
        discovery=discovery,
        usage=model.usage,
        research=research.state(
            plan.pairs,
            needs=plan.needs,
            areas=plan.areas,
            time_role=plan.time_role,
            references=[r.id for r in discovery.records] if discovery else [],
        ),
    )


def references(turn, proposal):
    history = turn.history
    offset = proposal.reference_turn
    if not 1 <= offset <= len(history):
        return []
    ids = history[-offset].recommendation_ids
    if proposal.references:
        ids = [ids[i - 1] for i in proposal.references if 1 <= i <= len(ids)]
    return list(dict.fromkeys(ids))[:LIMIT]


def explicitly_limited(message: str, value: str) -> bool:
    """Require a restriction next to the proposed value in the current message."""
    text = " ".join(message.casefold().split())
    name = re.escape(value.casefold())
    if value == "Datasets":
        name = r"data[ -]?sets?"
    elif value.endswith("s"):
        name += "?"
    elif value == "Shapefile":
        name += "s?"
    prefix = (
        r"(?<!not )(?<!don't )\b(?:only|just|exclusively|must be|has to be|have to be|"
        r"(?:limit|restrict)(?: results)? to|(?:limited|restricted) to)"
        r" (?:show (?:me )?|include |return )?(?:in )?"
    )
    return bool(
        re.search(rf"{prefix}{name}\b", text)
        or re.search(rf"(?<!not )\b{name}(?: format| access)? (?:only|required)\b", text)
    )


def missing_limit(proposal, pairs, stated_years, message):
    """Compare this turn's requested limits with the actual catalog scope."""
    scope = catalog.arguments(pairs)
    includes = scope["include_filters"]
    for field_name, value in (
        (catalog.CLASS, proposal.resource_class),
        ("dct_format_s", proposal.file_format),
        ("dct_accessRights_s", proposal.access),
    ):
        if value is None or not explicitly_limited(message, value):
            continue
        active = scope["fq"].get(field_name, [])
        if isinstance(active, str):
            active = [active]
        if value not in (
            *active,
            *includes.get(field_name, []),
            *includes.get(field_name + ".keyword", []),
        ):
            return True

    # Global bounds are explicit publication limits. Per-need dates can be
    # inferred, so require a year in this turn. An exclusive limit may have
    # been converted to a different inclusive year by the planner.
    dates = includes.get("year_range", {})
    windows = [investigation.window(proposal.start, proposal.end)]
    if stated_years and proposal.time_role not in {"event", "attribute"}:
        windows.extend(investigation.window(n.first, n.last) for n in proposal.needs[:3])
    return any(
        year is not None and dates.get(bound) != str(year)
        for first, last in windows
        for bound, year in (("start", first), ("end", last))
    )


async def plan(turn, theme, model):
    pairs = catalog.parse_context(turn.search_params)
    result = Plan(pairs)
    if turn.selected_ids:
        result.selected = list(dict.fromkeys(turn.selected_ids))
        return result
    if (
        turn.mode == "keyword"
        or catalog.literal(turn.message if turn.mode == "auto" else "", pairs)
        or (
            turn.mode == "auto"
            and not turn.history
            and not catalog.QUESTION.search(turn.message)
            and not turn.message.endswith("?")
        )
    ):
        result.pairs = research.replace_query(pairs, turn.message)
        return reply(model, result, "keyword", "Showing keyword results.")
    prior = turn.research if turn.history else None
    context = {
        "message": turn.message,
        "history": [e.model_dump() for e in turn.history],
        "search": [(k, v) for k, v in pairs if not k.startswith(catalog.GEO)],
        "map_filter": any(k.startswith(catalog.GEO) for k, _ in pairs),
        "prior_state": prior.model_dump() if prior else None,
    }
    raw = await model.generate(investigation.PLAN, context, investigation.Blueprint)
    prepared = investigation.prepare(raw, prior, pairs, turn.message)
    result = Plan(pairs, prepared.needs, prepared.areas, prepared.time_role)
    result.stated_years = {int(y) for y in re.findall(r"\b(\d{4})s?\b", turn.message)}
    result.show_filter_notice = missing_limit(raw, pairs + theme, result.stated_years, turn.message)
    if raw.action in {"compare", "discuss_previews"} and turn.history:
        result.selected = references(turn, raw)
        if not result.selected:
            return reply(model, result, "clarify", "Which record should I check?")
        return result
    if not result.needs:
        return reply(
            model,
            result,
            "guidance" if raw.action == "guidance" else "clarify",
            "What topic should I look for in the catalog?",
        )
    result.pairs = research.replace_query(pairs, keyword(result.needs[0], result.areas))
    return result


def keyword(need, areas):
    place = areas[0].name if areas else ""
    return f"{need.term} {place}".strip()


def interleave(groups):
    return list(dict.fromkeys(i for row in zip_longest(*groups) for i in row if i))


def interval(text):
    """A complete year, calendar date or closed range. Never infer missing endpoints."""
    if re.fullmatch(r"[1-9]\d{3}-\d\d-\d\d", text):
        try:
            year = date.fromisoformat(text).year
        except ValueError:
            return None
        return year, year
    match = re.fullmatch(r"([1-9]\d{3})(?:\s*(?:[-–—/]|to)\s*([1-9]\d{3}))?", text)
    if match:
        lo, hi = int(match[1]), int(match[2] or match[1])
        return (lo, hi) if lo <= hi else None
    return None


def period_note(row, need, plan):
    dates = dict(plan.pairs)
    first, last = dates.get(catalog.YEAR + "[start]"), dates.get(catalog.YEAR + "[end]")
    period = "requested period"
    field = "dct_issued_s"
    if need.first or need.last:
        first, last = need.first, need.last
        if {first, last} - {None} - plan.stated_years:
            period = f"inferred period ({first or '…'}–{last or '…'})"
        if plan.time_role == "observation":
            field = "dct_temporal_sm"
    if not first and not last:
        if not any(row.get(k) for k in ("dct_issued_s", "dct_temporal_sm", "gbl_indexYear_im")):
            return "Date not listed."
        return ""
    periods = [interval(s.strip()) for s in re.split(r"[;,|]", row.get(field, ""))]
    if not all(periods):
        return f"{period.capitalize()} not confirmed."
    if any(v and not re.fullmatch(r"[1-9]\d{3}", str(v)) for v in (first, last)):
        return f"{period.capitalize()} not confirmed."
    if any(lo <= int(last or 9999) and hi >= int(first or 1) for lo, hi in periods):
        return f"Date overlaps the {period}."
    return f"Listed date is outside the {period}."


def label(row, need, plan):
    notes = []
    scope = plan.pairs
    if plan.areas:
        area = plan.areas[0]
        scope = [("geo_label", ", ".join(filter(None, (area.name, area.parent))))]
    location = geography.region(scope)
    if any(location):
        coverage = geography.coverage(row, location)
        if coverage == "regional":
            notes.append("Regional coverage. Local coverage unconfirmed.")
        elif not coverage:
            notes.append("Place not confirmed in catalog fields.")
        else:
            notes.append("Catalog names the requested place.")
    if note := period_note(row, need, plan):
        notes.append(note)
    return (
        " ".join(notes)
        or row.get("dct_description_sm", "")[:140]
        or "Check the catalog record for details."
    )


async def search(plan, theme):
    """One ordinary catalog search per need, merged in rank order."""
    filters = [(k, v) for k, v in plan.pairs if k != "q"]
    attempts, groups, origins = [], [], {}
    if plan.selected:
        ordered = plan.selected
    else:
        for need in plan.needs[:3]:
            term = keyword(need, plan.areas)
            ids, total = await catalog.search_ids(filters + [("q", term)] + theme, limit=LIMIT)
            attempts.append(service.SearchAttempt(term=term, hits=total, filters=filters))
            groups.append(ids)
            for rid in ids:
                origins.setdefault(rid, need)
        ordered = interleave(groups)

    ordered = await catalog.eligible_ids(filters + theme, ordered) if ordered else []
    rows = await catalog.evidence(ordered) if ordered else {}
    records = []
    for rid in ordered:
        if rid not in rows or rid in {".", ".."}:
            continue
        row = rows[rid]
        reason = label(row, origins[rid], plan) if rid in origins else "Selected catalog record."
        records.append(
            service.CatalogRecord(
                id=rid,
                title=row["dct_title_s"],
                url="/resources/" + quote(rid, safe=""),
                reason=reason,
            )
        )
        if len(records) == LIMIT:
            break
    return service.Discovery(records=records, attempts=attempts)


async def respond(turn, theme, provider):
    prepared = await plan(turn, theme, provider)
    if isinstance(prepared, service.Reply):
        return prepared
    discovery = await search(prepared, theme)
    if not discovery.records:
        return reply(provider, prepared, "empty", "No public records found.", discovery=discovery)
    message = FILTER_NOTICE if prepared.show_filter_notice else None
    return reply(provider, prepared, "results", message, discovery=discovery)
