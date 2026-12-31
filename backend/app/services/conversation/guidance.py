"""Reviewed research destinations. No model-generated URLs or outbound patron queries."""

import re

from pydantic import BaseModel

from . import catalog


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
