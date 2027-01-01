"""Check catalog coverage separately from bounding-box intersection."""

import re

from . import catalog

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


def contains(text, name):
    return bool(name and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I))


def region(pairs):
    params = dict(pairs)
    label = params.get("geo_label") or params.get(catalog.SPATIAL, "")
    parts = [p.strip() for p in label.split(",")]
    state = next((s for s in reversed(parts) if s in STATES), "")
    return (parts[0] if len(parts) > 1 or not state else ""), state


def coverage(row, area):
    """Exact local evidence outranks regional coverage. Reject conflicting localities."""
    local, state = area
    title = row.get("dct_title_s", "")
    spatial = row.get("dct_spatial_sm", "")
    labels = f"{spatial} {title}"
    if state and not contains(labels, state):
        return None
    if not local or contains(labels, local):
        return "local"
    if not state or re.search(r"\bcounty\b", title, re.I):
        return None
    if spatial.strip() == state or contains(title, "statewide"):
        return "regional"
    return None


def verify(pool, scope):
    # A manually drawn area or explicit overlap search already carries its own semantics.
    area = region(scope)
    result = {}
    for rid, row in pool.items():
        kind = coverage(row, area)
        if kind:
            if kind == "regional":
                row["coverage_note"] = "Regional lead only. Local coverage needs verification."
            result[rid] = row
    return result
