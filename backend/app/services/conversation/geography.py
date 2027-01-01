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
    """Qualify place labels without changing the record order."""
    local, state = area
    title = row.get("dct_title_s", "")
    spatial = row.get("dct_spatial_sm", "")
    labels = f"{spatial} {title}"
    if state and not state_match(labels, state):
        return None
    if not local or contains(labels, local):
        return "local"
    if not state or re.search(r"\bcounty\b", title, re.I):
        return None
    if spatial.strip() == state or contains(title, "statewide"):
        return "regional"
    return None


def state_match(text, state):
    # Avoid matching a state inside another state name.
    others = [s for s in STATES if s != state and contains(s, state)]
    for other in others:
        text = re.sub(r"(?<!\w)" + re.escape(other) + r"(?!\w)", "", text, flags=re.I)
    return contains(text, state)
