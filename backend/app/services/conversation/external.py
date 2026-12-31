"""Optional official-source lookups. Only controlled terms ever leave the catalog."""

import asyncio
import json
import os
import re
import time
from urllib.parse import unquote, urlencode

import httpx

from . import catalog, guidance

TERMS = set(
    """aerial agriculture buildings census chicago cities climate corn drainage elevation farming
flood floods forests housing lake land landuse livestock maps mississippi parks pollution
population railroad railroads river roads shoreline soils superior topographic traffic
transportation water wetlands wheat zoning""".split()
)
STATES = """Alabama
Alaska
Arizona
Arkansas
California
Colorado
Connecticut
Delaware
Florida
Georgia
Hawaii
Idaho
Illinois
Indiana
Iowa
Kansas
Kentucky
Louisiana
Maine
Maryland
Massachusetts
Michigan
Minnesota
Mississippi
Missouri
Montana
Nebraska
Nevada
New Hampshire
New Jersey
New Mexico
New York
North Carolina
North Dakota
Ohio
Oklahoma
Oregon
Pennsylvania
Rhode Island
South Carolina
South Dakota
Tennessee
Texas
Utah
Vermont
Virginia
Washington
West Virginia
Wisconsin
Wyoming""".splitlines()
CACHE = {}


def terms(pairs):
    p = dict(pairs)
    q = p.get("q", "")
    subject = (
        "hogs"
        if catalog.SWINE.search(q)
        else " ".join(sorted(TERMS.intersection(q.lower().split()))[:4])
    )
    place = p.get(catalog.SPATIAL, "")
    return subject, place if place in STATES else ""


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
    key = subject, place, start, end
    if key in CACHE and time.monotonic() - CACHE[key][0] < 600:
        return CACHE[key][1]
    sources = ["LOC"]
    if place and subject in {"hogs", "corn", "wheat", "livestock", "agriculture"}:
        sources.insert(0, "CENSUS")
    if os.getenv("DATA_GOV_API_KEY"):
        sources.append("DATA")
    if os.getenv("NASS_API_KEY") and place and subject in {"hogs", "corn", "wheat"}:
        sources.append("NASS")

    async def attempt(source):
        try:
            async with asyncio.timeout(2.5):
                return await search(source, *key)
        except Exception:
            return []

    results = [r for group in await asyncio.gather(*map(attempt, sources)) for r in group]
    if len(CACHE) >= 128:
        CACHE.pop(next(iter(CACHE)))
    CACHE[key] = (time.monotonic(), results)
    return results


async def supplement(reply, turn, emit):
    if (
        reply.status not in {"guidance", "empty"}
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
    hits = await lookup(reply.search_params)

    def canonical(url):
        return unquote(url).casefold().rstrip("/")

    found = {canonical(h.url) for h in hits}
    reply.external_sources = hits + [
        s for s in reply.external_sources if canonical(s.url) not in found
    ]
