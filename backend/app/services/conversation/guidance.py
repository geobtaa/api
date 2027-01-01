"""Reviewed research destinations. No model-generated URLs or outbound patron queries."""

import re

from pydantic import BaseModel

from . import catalog, geography


class Destination(BaseModel):
    retrieved: bool = False
    title: str
    url: str
    detail: str


OUTSIDE = re.compile(
    r"\b(?:outside (?:of )?(?:the |this )?geo\s*portal|where else (?:can|could|should|do) "
    r"(?:i|we) (?:find|look|search|get)|other (?:sites|websites|catalogs|databases) "
    r"(?:can|could|should) (?:i|we)|external (?:sources|sites|catalogs))\b",
    re.I,
)

USDA = Destination(
    title="USDA Quick Stats",
    url="https://www.nass.usda.gov/Quick_Stats/index.php",
    detail="Compare agricultural statistics by commodity, state, geography and year.",
)
IOWA_HOGS = Destination(
    title="USDA Census of Agriculture · Iowa, Table 12 (PDF)",
    url="https://www.nass.usda.gov/sites/default/files/publications/agcensus/2022/"
    "Full_Report/Volume_1%2C_Chapter_2_County_Level/Iowa/st19_2_012_012.pdf",
    detail="Compare hog and pig inventory and sales across Iowa counties for 2017 and 2022.",
)
ATLAS = Destination(
    title="USDA Ag Census Web Maps",
    url="https://www.nass.usda.gov/Publications/AgCensus/2022/Online_Resources/"
    "Ag_Census_Web_Maps/Data_download/index.php",
    detail="Download the 2022 county data and documentation for mapping.",
)
DATA = Destination(
    title="Data.gov",
    url="https://catalog.data.gov/",
    detail="Search U.S. government datasets by topic and location. Check the coverage dates.",
)


def recommend(message: str, pairs: catalog.Pairs, questions: list[str]):
    # Prefer the active query to older subjects in a long conversation.
    params = dict(pairs)
    topic = params.get("q") or " ".join(questions[-2:])
    place = params.get(catalog.SPATIAL) or params.get("geo_label", "")
    context = f"{message} {topic}"
    if catalog.SWINE.search(context) and re.search(r"\biowa\b", f"{place} {message}", re.I):
        return (
            "I’d start with USDA’s Iowa county tables. For a longer series, search Quick Stats "
            "for hogs in Iowa and select the years you need. Inventory and sales measure "
            "different things, so choose one before comparing counties.",
            [IOWA_HOGS, USDA, ATLAS],
        )
    if catalog.SWINE.search(context) or re.search(
        r"\b(?:agricultur\w*|farms?|livestock|crops?)\b", context, re.I
    ):
        return (
            "Try USDA’s agricultural statistics for county comparisons and its atlas for mapping.",
            [USDA, ATLAS],
        )
    return (
        "For U.S. data, try the federal catalog. For other regions, look for the national "
        "mapping agency or the local library’s map collection.",
        [DATA],
    )


# Static source guides are leads, even when live lookup is enabled. Never label
# these as records returned by a provider or proof of coverage for a locality.
GUIDES = [
    (
        r"\bsoil(?:s| survey)?\b",
        "USDA · Web Soil Survey",
        "https://websoilsurvey.nrcs.usda.gov/app/",
        (
            "Select the county or draw an area of interest. Open Soil Map and check "
            "suitability ratings. Soil properties alone cannot establish what was "
            "planted."
        ),
    ),
    (
        r"\b(?:sanborn|fire insurance)\b",
        "Library of Congress · Sanborn maps",
        "https://www.loc.gov/collections/sanborn-maps/about-this-collection/",
        (
            "Search by city and edition. Use the volume key to locate the sheets "
            "covering your site and check revision dates."
        ),
    ),
    (
        r"\b(?:panoram\w+|bird['’]?s?[- ]eye)\b",
        "Library of Congress · Panoramic maps",
        "https://www.loc.gov/collections/panoramic-maps/about-this-collection/",
        (
            "Search by city, then inspect the high-resolution image for landmarks. "
            "Artistic perspective can distort distances."
        ),
    ),
    (
        r"\bwetlands?\b",
        "US Fish and Wildlife Service · National Wetlands Inventory",
        "https://www.fws.gov/program/national-wetlands-inventory/download-state-wetlands-data",
        (
            "Download the state layer and clip to your study boundary. Check source "
            "imagery dates and classification changes before estimating loss."
        ),
    ),
    (
        r"\b(?:flood\w*|FEMA)\b",
        "FEMA · National Flood Hazard Layer",
        "https://msc.fema.gov/portal/advanceSearch",
        (
            "Choose state and county, then look for the effective NFHL GIS download. "
            "Check flood zones and effective dates."
        ),
    ),
    (
        r"\b(?:building|structure)s? footprints?\b",
        "Microsoft · US Building Footprints",
        "https://github.com/microsoft/USBuildingFootprints",
        (
            "Download the state GeoJSON, check imagery dates and clip to the county. "
            "Inspect automated outlines for omissions."
        ),
    ),
    (
        r"\b(?:rent(?:ers?|al|s)?|housing cost)\b.*\b(?:income|burden)\b|\bB25070\b",
        "Census Bureau · ACS 5-year table B25070",
        "https://api.census.gov/data/2023/acs/acs5/groups/B25070.html",
        (
            "For a 30% or higher gross rent share, sum B25070_007E through B25070_010E. "
            "Divide by B25070_001E minus B25070_011E (not computed). Use tract "
            "estimates, check margins of error and join by GEOID."
        ),
    ),
    (
        r"\b(?:milk cows?|dairy|cattle)\b",
        "USDA · Census of Agriculture",
        "https://www.nass.usda.gov/AgCensus/",
        (
            "Choose the state and county tables. In Cattle and Calves, compare farms "
            "reporting milk cows and head of milk cows separately. Flag suppressed "
            "values."
        ),
    ),
]


def guides(message, pairs):
    local, state = geography.region(pairs)
    if local and not state:
        return []
    text = f"{message} {dict(pairs).get('q', '')}"
    items = [
        Destination(title=title, url=url, detail=detail)
        for pattern, title, url, detail in GUIDES
        if re.search(pattern, text, re.I)
    ]
    if state == "Minnesota" and re.search(r"\baerial\w*\b", text, re.I):
        items.append(
            Destination(
                title="University of Minnesota · Borchert Map Library",
                url=(
                    "https://www.lib.umn.edu/collections/borchert/aerial-photography-and- "
                    "remote-sensed-imagery"
                ),
                detail=(
                    "Use the historical aerial photo collections to locate flights over the "
                    "study area. Check dates and frame coverage for each period."
                ),
            )
        )
    return items
