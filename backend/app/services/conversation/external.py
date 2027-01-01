"""Optional official-source lookups. Only controlled terms ever leave the catalog."""

import asyncio
import json
import os
import re
import time
from urllib.parse import unquote, urlencode

import httpx

from . import catalog, geography, guidance

TERMS = set(
    """aerial agriculture buildings census chicago cities climate corn drainage elevation farming
flood floods forests housing lake land landuse livestock maps mississippi parks pollution
population railroad railroads river roads shoreline soils superior topographic traffic
transportation water wetlands wheat zoning""".split()
)
CACHE = {}


def terms(pairs):
    p = dict(pairs)
    q = p.get("q", "")
    subject = (
        "hogs"
        if catalog.SWINE.search(q)
        else " ".join(sorted(TERMS.intersection(q.lower().split()))[:4])
    )
    if re.search(r"\b(?:dairy|milk cows?|cattle)\b", q, re.I):
        subject = "cattle"
    _, place = geography.region(pairs)
    return subject, place


async def read(url, params, headers=None, *, html=False):
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        async with client.stream("GET", url, params=params, headers=headers) as response:
            response.raise_for_status()
            body = bytearray()
            async for block in response.aiter_bytes():
                body.extend(block)
                if len(body) > 1500000:
                    raise ValueError("Oversized response")
            return bytes(body) if html else json.loads(body)


async def search(source, subject, place, start, end):
    q = f"{subject} {place}".strip()
    if source == "CENSUS":
        from lxml import html

        root = "https://www.nass.usda.gov"
        page = (
            root
            + "/publications/agcensus/2022/full-report/volume-1-chapter-2-county-level/"
            + place.lower().replace(" ", "-")
        )
        doc = html.fromstring(await read(page, {}, html=True))
        results = []
        for link in doc.xpath("//a[@href]"):
            url = link.get("href").removeprefix(root)
            title = " ".join(link.text_content().split())
            if (
                not re.fullmatch(
                    r"/sites/default/files/publications/agcensus/2022/[a-zA-Z0-9/_%,.-]+\.pdf", url
                )
                or ".." in url
            ):
                continue
            if subject in title.casefold() and any(
                int(start) <= year <= int(end) and str(year) in title for year in (2017, 2022)
            ):
                results.append(
                    guidance.Destination(
                        title=f"USDA · {place} · {title[:140]}",
                        url=root + url,
                        detail="County table from the 2022 Census of Agriculture.",
                        retrieved=True,
                    )
                )
        return results[:2]

    def relevant(row):
        text = " ".join(
            str(row.get(k, "")) for k in ("title", "description", "subject", "location")
        )
        tokens = {t.rstrip("s") for t in re.findall(r"\w+", text.casefold())}
        if not all(t.rstrip("s") in tokens for t in q.casefold().split()):
            return False
        date = str(row.get("date", ""))[:4]
        return not date.isdecimal() or int(start) <= int(date) <= int(end)

    if source == "LOC":
        data = await read("https://www.loc.gov/maps/", {"fo": "json", "q": q, "c": "3"})
        return [
            guidance.Destination(
                title=f"Library of Congress · {str(row['title'])[:160]}",
                url=row["url"],
                detail="Map catalog result. Check dates and coverage.",
                retrieved=True,
            )
            for row in data["results"][:3]
            if relevant(row)
            and re.fullmatch(r"https://www\.loc\.gov/item/[\w.-]+/", row.get("url", ""))
        ][:2]
    if source == "DATA":
        data = await read(
            "https://api.gsa.gov/technology/datagov/v4/search",
            {"q": q, "per_page": 3},
            {"X-Api-Key": os.environ["DATA_GOV_API_KEY"]},
        )
        results = []
        for row in data["results"]:
            if not relevant(row):
                continue
            slug = row.get("slug", "")
            url = (
                f"https://catalog.data.gov/dataset/{slug}"
                if re.fullmatch(r"[\w-]+", slug)
                else "https://catalog.data.gov/?" + urlencode({"q": row["title"][:150]})
            )
            results.append(
                guidance.Destination(
                    title=f"Data.gov · {row['title'][:160]}",
                    url=url,
                    detail="Dataset search result. Verify scope with the publisher.",
                    retrieved=True,
                )
            )
        return results[:2]
    params = {
        "commodity_desc": subject.upper(),
        "state_name": place.upper(),
        "agg_level_desc": "STATE",
        "year__GE": start,
        "year__LE": end,
        "format": "JSON",
        "key": os.environ["NASS_API_KEY"],
    }
    # The credential must never appear in a URL logged by the HTTP client.
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        response = await client.post("https://quickstats.nass.usda.gov/api/api_GET/", data=params)
        response.raise_for_status()
        if len(response.content) > 1500000:
            return []
        rows = response.json()["data"]
    return [
        guidance.Destination(
            title="USDA Quick Stats",
            url=guidance.USDA.url,
            detail=f"{r['year']} · {place} · {r['short_desc'][:180]}",
            retrieved=True,
        )
        for r in rows[:2]
    ]


async def lookup(pairs):
    subject, place = terms(pairs)
    if not subject:
        return []
    params = dict(pairs)
    start, end = [
        params.get(f"{catalog.YEAR}[{name}]", default)
        for name, default in [("start", "1900"), ("end", "2100")]
    ]
    if not all(re.fullmatch("[0-9]{4}", y) for y in (start, end)):
        return []
    locality, _ = geography.region(pairs)
    if locality and not place:
        return []
    key = subject, place, start, end, locality, params.get(catalog.CLASS_KEY)
    if key in CACHE and time.monotonic() - CACHE[key][0] < 600:
        return CACHE[key][1]
    sources = [] if params.get(catalog.CLASS_KEY) == "Datasets" or subject == "cattle" else ["LOC"]
    if (
        not locality
        and place
        and subject in {"cattle", "hogs", "corn", "wheat", "livestock", "agriculture"}
    ):
        sources.insert(0, "CENSUS")
    if os.getenv("DATA_GOV_API_KEY"):
        sources.append("DATA")
    if (
        not locality
        and os.getenv("NASS_API_KEY")
        and place
        and subject in {"hogs", "corn", "wheat"}
    ):
        sources.append("NASS")

    async def attempt(source):
        try:
            async with asyncio.timeout(2.5):
                rows = await search(source, subject, place, start, end)
                if source in {"LOC", "DATA"}:
                    return [
                        r
                        for r in rows
                        if all(
                            geography.contains(r.title, name) for name in (locality, place) if name
                        )
                    ]
                return rows
        except Exception:
            return []

    results = [r for group in await asyncio.gather(*map(attempt, sources)) for r in group]
    if len(CACHE) >= 128:
        CACHE.pop(next(iter(CACHE)))
    CACHE[key] = (time.monotonic(), results)
    return results


async def supplement(reply, turn, emit):
    guides = guidance.guides(turn.message, reply.search_params)
    if reply.status in {"keyword", "clarify"}:
        return
    if guides:
        reply.external_sources = guides
        if (
            reply.status in {"empty", "results"}
            and reply.steps
            and not reply.citations
            and not reply.visual_matches
        ):
            reply.answer = "I couldn’t verify a local match. " + (
                f"I’d start with {guides[0].title}."
                if len(guides) == 1
                else "Here are sources to check separately for each part of your project."
            )
            reply.suggestions = []
    if (
        not guidance.OUTSIDE.search(turn.message)
        and not re.search(r"\b(?:USDA|NASS|Library of Congress|Data\.gov)\b", turn.message, re.I)
        and not any(s.count == 0 for s in reply.steps)
        and reply.status not in {"guidance", "empty"}
        and not reply.related_url
        and not (
            reply.total_count is not None and reply.inspected_count and not reply.supported_count
        )
    ):
        return
    if not reply.external_sources:
        _, reply.external_sources = guidance.recommend(
            turn.message, reply.search_params, [t.question for t in turn.history]
        )
    if not turn.allow_external or os.getenv("CONVERSATION_EXTERNAL_ENABLED") != "true":
        return
    if emit:
        await emit(
            "checking",
            {"answer": reply.answer, "citations": [c.model_dump() for c in reply.citations]},
        )
    # Do not require a single external record to contain every requested layer.
    base = [(k, v) for k, v in reply.search_params if k != "q"]
    queries = {}
    for step in reply.steps:
        if step.fit == "supported" and not guidance.OUTSIDE.search(turn.message):
            continue
        for term in step.tried:
            scope = base + [("q", term)]
            key = terms(scope)
            if key[0]:
                queries.setdefault(key, scope)
                break
    scopes = list(queries.values())[:3] or [reply.search_params]
    groups = await asyncio.gather(*(lookup(scope) for scope in scopes))
    hits = list({hit.url: hit for group in groups for hit in group}.values())[:5]
    if hits and reply.status in {"empty", "guidance"} and not reply.citations:
        reply.answer = "I found an outside source to check. " + hits[0].title + "."
        reply.suggestions = []

    def canonical(url):
        return unquote(url).casefold().rstrip("/")

    found = {canonical(h.url) for h in hits}
    reply.external_sources = hits + [
        s for s in reply.external_sources if canonical(s.url) not in found
    ]
