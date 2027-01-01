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
    if state and not state_match(labels, state):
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


def state_match(text, state):
    # Avoid matching a state inside another state name.
    others = [s for s in STATES if s != state and contains(s, state)]
    for other in others:
        text = re.sub(r"(?<!\w)" + re.escape(other) + r"(?!\w)", "", text, flags=re.I)
    return contains(text, state)


def validate_area(pool, area):
    """Apply the original geographic request even when a search tool used broader terms."""
    if area.kind == "state" and area.name in STATES:
        return {
            rid: r
            for rid, r in pool.items()
            if state_match(r.get("dct_spatial_sm", "") + " " + r.get("dct_title_s", ""), area.name)
        }
    kept = {}
    for rid, row in pool.items():
        spatial = row.get("dct_spatial_sm", "")
        title = row.get("dct_title_s", "")
        labels = spatial + " " + title
        if (
            area.parent in STATES
            and not state_match(labels, area.parent)
            and (spatial or any(contains(title, state) for state in STATES))
        ):
            continue
        if area.parent and area.parent not in STATES and area.kind in {"settlement", "district"}:
            # Qualified lookups outside US state boundaries need positive parent evidence.
            if area.parent.lower() not in {
                "us",
                "usa",
                "united states",
                "united states of america",
            } and not contains(labels, area.parent):
                continue
        text = (
            labels + " " + row.get("dct_description_sm", "") + " " + row.get("dct_subject_sm", "")
        )
        if contains(text, area.name):
            kept[rid] = row
        elif "coverage_note" in row or (
            area.parent and contains(labels, area.parent) and contains(title, "statewide")
        ):
            kept[rid] = dict(
                row, coverage_note="Regional lead only. Local coverage needs verification."
            )
    return kept
