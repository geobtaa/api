"""Read-only OGM projection of saved descriptive metadata and Distributions."""

import json

from app.resources import service
from app.resources.profile import PROFILE, box, coordinate
from app.resources.validation import VOCABULARY


async def record(engine, actor, identifier):
    item = await service.detail(engine, actor, identifier)
    metadata = {
        name: value
        for name, value in item["metadata"].items()
        if name in PROFILE
        and name
        not in {"b1g_adminNote_sm", "b1g_adminTags_sm", "date_created_dtsi", "date_modified_dtsi"}
    }
    metadata["id"] = item["id"]
    metadata["gbl_mdVersion_s"] = "Aardvark"
    if text := metadata.get("dcat_bbox"):
        try:
            west, south, east, north = box(text)
            metadata["dcat_bbox"] = (
                "ENVELOPE(" + ",".join(map(coordinate, (west, east, north, south))) + ")"
            )
        except ValueError:
            pass  # Preserve legacy source text for review.

    if ranges := metadata.get("gbl_dateRange_drsim"):
        if len(ranges) == 1 and len(ranges[0]) == 9 and ranges[0][4] == "-":
            metadata["gbl_dateRange_drsim"] = [f"[{ranges[0][:4]} TO {ranges[0][5:]}]"]
    types = {entry["id"]: entry["uri"] for entry in VOCABULARY}
    grouped = {}
    for link in item["distributions"]:
        grouped.setdefault(types[link["distribution_type_id"]], []).append(
            {"url": link["url"], **({"label": link["label"]} if link["label"] else {})}
        )
    references = {
        uri: links[0]["url"] if len(links) == 1 and "label" not in links[0] else links
        for uri, links in grouped.items()
    }
    metadata["dct_references_s"] = json.dumps(references)
    return metadata
