"""Deterministic extent classification using land boundaries, never place-name guesses."""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from functools import cached_property

from pyproj import Geod
from shapely import STRtree, affinity, segmentize
from shapely.geometry import GeometryCollection, Polygon, box
from shapely.ops import unary_union

VERSION = "overture-extent-v1"
DEFAULT_RELEASE = "2026-10-21.0"
CATEGORIES = (
    "local",
    "county_wide",
    "regional",
    "statewide",
    "multi_state",
    "national",
    "international",
    "global",
    "unknown",
)
LABELS = dict(
    zip(
        CATEGORIES,
        (
            "Local",
            "County-wide",
            "Regional",
            "Statewide",
            "Multi-state",
            "National",
            "International",
            "Global",
            "Unknown",
        ),
    )
)
STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO "
    "MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
GEOD = Geod(ellps="WGS84")


def polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from polygons(part)


def normalize_land(geometry):
    """Unwrap individual rings, then split at the dateline without losing islands."""

    def unwrap(coords):
        result = []
        for lon, lat, *_ in coords:
            if result:
                while lon - result[-1][0] > 180:
                    lon -= 360
                while lon - result[-1][0] < -180:
                    lon += 360
            result.append((lon, lat))
        return result

    parts = []
    for poly in polygons(geometry):
        west, south, east, north = poly.bounds
        # Polar caps legitimately close along the full longitude range at a pole.
        # Unwrapping that closing edge would collapse their area.
        if east - west >= 350 and (south <= -89.999999 or north >= 89.999999):
            if not poly.is_valid:
                raise ValueError("Invalid polar reference polygon")
            parts.append(poly.intersection(box(-180, -90, 180, 90)))
            continue
        shell = unwrap(poly.exterior.coords)
        holes = []
        center = sum(x for x, _ in shell) / len(shell)
        for ring in poly.interiors:
            hole = unwrap(ring.coords)
            shift = round((center - sum(x for x, _ in hole) / len(hole)) / 360) * 360
            holes.append([(x + shift, y) for x, y in hole])
        unwrapped = Polygon(shell, holes)
        if not unwrapped.is_valid:
            raise ValueError("Invalid or ambiguous reference polygon")
        for shift in (-720, -360, 0, 360, 720):
            clipped = affinity.translate(unwrapped, xoff=shift).intersection(
                box(-180, -90, 180, 90)
            )
            parts.extend(polygons(clipped))
    result = unary_union(parts)
    if result.is_empty or not result.is_valid:
        raise ValueError("Missing or invalid land geometry")
    return result


def area(geometry):
    """Ellipsoidal square meters; small tiles avoid hemisphere/complement ambiguity."""
    if geometry.is_empty:
        return 0.0
    from shapely.geometry.polygon import orient

    total = 0.0
    west, south, east, north = geometry.bounds
    for x in range(-180, 180, 90):
        if x > east or x + 90 < west:
            continue
        for y in (-90, 0):
            if y > north or y + 90 < south:
                continue
            for poly in polygons(geometry.intersection(box(x, y, x + 90, y + 90))):
                total += abs(GEOD.geometry_area_perimeter(orient(segmentize(poly, 0.25)))[0])
    return total


def envelope(geometry):
    """Smallest circular longitude envelope of the polygon parts."""
    intervals = sorted((p.bounds[0], p.bounds[2]) for p in polygons(geometry))
    if not intervals:
        return GeometryCollection()
    merged = []
    for lo, hi in intervals:
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(hi, merged[-1][1])
        else:
            merged.append([lo, hi])
    gaps = [(merged[i + 1][0] - hi, hi, merged[i + 1][0]) for i, (_, hi) in enumerate(merged[:-1])]
    gaps.append((merged[0][0] + 360 - merged[-1][1], merged[-1][1], merged[0][0]))
    _, east, west = max(gaps)
    _, south, _, north = geometry.bounds
    return bounds_geometry(west, south, east, north)


def bounds_geometry(west, south, east, north):
    if west <= east:
        return box(west, south, east, north)
    return unary_union([box(west, south, 180, north), box(-180, south, east, north)])


def parse_bbox(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("missing_bounds")
    match = re.fullmatch(r"\s*ENVELOPE\s*\(([^)]+)\)\s*", raw, re.IGNORECASE)
    try:
        values = [float(v.strip()) for v in (match[1] if match else raw).split(",")]
        if len(values) != 4 or not all(math.isfinite(v) for v in values):
            raise ValueError
        west, east, north, south = values if match else (values[0], values[2], values[3], values[1])
        if not (-180 <= west <= 180 and -180 <= east <= 180 and -90 <= south < north <= 90):
            raise ValueError
        span = east - west if east >= west else east + 360 - west
        if span <= 0:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("invalid_or_zero_area_bounds") from None
    return bounds_geometry(west, south, east, north), span, north - south


def fingerprint(raw, release):
    return hashlib.sha256(json.dumps([raw, release, VERSION], sort_keys=True).encode()).hexdigest()


@dataclass
class Reference:
    id: str
    name: str
    subtype: str
    country: str
    region: str | None
    state_id: str | None
    geometry: object
    synthetic: bool = False
    ambiguous: bool = False

    @cached_property
    def envelope(self):
        return envelope(self.geometry)

    @cached_property
    def area(self):
        return area(self.geometry)

    @cached_property
    def envelope_area(self):
        return area(self.envelope)

    def identity(self):
        return {
            "id": self.id,
            "name": self.name,
            "subtype": self.subtype,
            "region": self.region,
            "synthetic": self.synthetic,
        }


class Classifier:
    def __init__(self, references, release):
        self.references = list(references)
        self.release = release
        self.by_id = {r.id: r for r in self.references if not r.synthetic}
        self.tree = STRtree([r.geometry for r in self.references])
        self.cache = {}

    def classify(self, raw):
        key = fingerprint(raw, self.release)
        if key in self.cache:
            return self.cache[key]
        result = self._classify(raw)
        result.update(
            source="overture", release=self.release, classifier_version=VERSION, fingerprint=key
        )
        if len(self.cache) >= 10000:
            self.cache.clear()
        self.cache[key] = result
        return result

    def _classify(self, raw):
        def result(category, reason, matches=(), metrics=()):
            state_ids = set()
            if category == "statewide":
                state_ids = {r.id for r in matches}
            elif category in {"local", "county_wide", "regional", "multi_state"}:
                state_ids = {r.state_id for r in matches if r.state_id}
            return {
                "category": category,
                "reason": reason,
                "divisions": [r.identity() for r in matches],
                "states": [self.by_id[s].identity() for s in sorted(state_ids) if s in self.by_id],
                "metrics": list(metrics),
            }

        try:
            bounds, lon_span, lat_span = parse_bbox(raw)
        except ValueError as exc:
            return result("unknown", str(exc))
        if lon_span >= 350 and lat_span >= 160:
            return result("global", "near_world_bounds")
        doc_area = area(bounds)
        if doc_area <= 0:
            return result("unknown", "invalid_or_zero_area_bounds")
        candidates = []
        for i in self.tree.query(bounds, predicate="intersects"):
            ref = self.references[i]
            intersection = area(bounds.intersection(ref.geometry))
            if intersection <= 0:
                continue
            if ref.ambiguous:
                return result("unknown", "ambiguous_reference")
            coverage = min(1.0, intersection / ref.area)
            fit = min(1.0, area(bounds.intersection(ref.envelope)) / doc_area)
            candidates.append(
                (
                    ref,
                    {
                        "division_id": ref.id,
                        "subtype": ref.subtype,
                        "coverage": coverage,
                        "extent_fit": fit,
                        "intersection_m2": intersection,
                    },
                )
            )
        candidates.sort(key=lambda item: (-item[1]["coverage"], -item[1]["extent_fit"], item[0].id))
        countries = [(r, m) for r, m in candidates if r.subtype == "country" and not r.synthetic]
        # Overlapping sovereign representations are ambiguous, not extra countries.
        land = unary_union([bounds.intersection(r.geometry) for r, _ in countries])
        total_land = area(land)
        if total_land and sum(m["intersection_m2"] for _, m in countries) > total_land * 1.01:
            return result("unknown", "overlapping_country_representations")
        for _, metrics in countries:
            metrics["land_share"] = metrics["intersection_m2"] / total_land if total_land else 0.0
        for subtype, category in (
            ("country", "national"),
            ("region", "statewide"),
            ("county", "county_wide"),
        ):
            matches = [
                (r, m)
                for r, m in candidates
                if r.subtype == subtype
                and m["coverage"] >= 0.90 - 1e-9
                and m["extent_fit"] >= 0.80 - 1e-9
            ]
            if matches:
                r, m = matches[0]
                return result(category, "whole_area_match", [r], [m])
        international = [
            (r, m) for r, m in countries if total_land and m["intersection_m2"] / total_land >= 0.20
        ]
        if len(international) >= 2:
            return result("international", "multiple_countries", *zip(*international))
        states = [(r, m) for r, m in candidates if r.subtype == "region"]
        multi = [(r, m) for r, m in states if m["coverage"] >= 0.20]
        if len(multi) >= 2:
            return result("multi_state", "multiple_states", *zip(*multi))
        local = [
            (r, m)
            for r, m in candidates
            if r.subtype == "county"
            and m["extent_fit"] >= 0.80
            and doc_area < 0.90 * r.envelope_area
        ]
        if local:
            r, m = local[0]
            return result("local", "subcounty_extent", [r], [m])
        if states:
            r, m = max(states, key=lambda item: item[1]["intersection_m2"])
            return result("regional", "partial_state_extent", [r], [m])
        return result(
            "unknown", "unsupported_or_offshore_extent", metrics=[m for _, m in candidates[:5]]
        )
