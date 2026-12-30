"""GeoBTAA Resource Metadata Profile v2, shared by editor, imports and export."""

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import get_args
from urllib.parse import urlsplit

from shapely import from_wkt, get_coordinates
from shapely.errors import GEOSException

from app.sources.schemas import Contributor

# Library of Congress ISO 639-2. Accept bibliographic and terminological codes.
LANGUAGE_ROWS = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts/iso639-2.json").read_text()
)
LANGUAGES = {
    key.casefold(): (code, name.split("; ")[0])
    for code, alt, name in LANGUAGE_ROWS
    for key in [code, alt, name, *name.split("; ")]
    if key
}
# Keep legacy ASCII input recognizable while emitting the LOC spelling.
LANGUAGES["luiseno"] = LANGUAGES["lui"]
DERIVED_FLAGS = {"gbl_indexYear_im": "index_year_derived", "dcat_centroid": "centroid_derived"}


def derivation_flags(changes, supplied):
    """Only mark values calculated by GEOMG. Never infer authorship from equality."""
    return {
        flag: bool(changes[name]) and name not in supplied
        for name, flag in DERIVED_FLAGS.items()
        if name in changes
    }


PROFILE = {
    f["name"]: f
    for f in json.loads(
        (Path(__file__).resolve().parents[2] / "contracts/resource_profile.json").read_text()
    )
}
SECTIONS = list(dict.fromkeys(f["section"] for f in PROFILE.values()))
MEDIATORS = [name for name in get_args(Contributor) if name != "BTAA-GIN"]
RELATIONSHIPS = {name for name, field in PROFILE.items() if field["section"] == "Relationships"}
SPECIAL = {"id", "source_id", "set_id", "b1g_publication_state_s"}
EDITABLE = {
    name
    for name, f in PROFILE.items()
    if name not in SPECIAL and f["control"] not in {"Nested table", "Read-only", "Hidden"}
}
LABELS = {name: f["label"] for name, f in PROFILE.items()}
CHOICES = {
    "gbl_resourceClass_sm": [
        "Collections",
        "Datasets",
        "Imagery",
        "Maps",
        "Web services",
        "Websites",
        "Other",
    ],
    "dcat_theme_sm": [
        "Agriculture",
        "Biology",
        "Boundaries",
        "Climate",
        "Economy",
        "Elevation",
        "Environment",
        "Events",
        "Geology",
        "Health",
        "Imagery",
        "Inland Waters",
        "Land Cover",
        "Location",
        "Military",
        "Oceans",
        "Property",
        "Society",
        "Structure",
        "Transportation",
        "Utilities",
    ],
    "dct_accessRights_s": ["Public", "Restricted"],
}


def box(text):
    envelope = re.fullmatch(r"ENVELOPE\s*\(([^()]*)\)", text.strip(), re.I)
    try:
        parts = [Decimal(x) for x in (envelope[1] if envelope else text).split(",")]
    except InvalidOperation as exc:
        raise ValueError from exc
    if not all(x.is_finite() for x in parts):
        raise ValueError
    if envelope:
        west, east, north, south = parts
    else:
        west, south, east, north = parts
    if not (-180 <= west <= 180 and -180 <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError
    return west, south, east, north


def years(ranges):
    result = set()
    for entry in ranges:
        match = re.fullmatch(r"(\d{4})-(\d{4})|\[(\d{4}) TO (\d{4})\]", entry)
        if not match:
            raise ValueError
        start, end = map(int, filter(None, match.groups()))
        if end < start:
            raise ValueError
        result.update(range(start, end + 1))
    return sorted(result)


def coordinate(value: Decimal) -> str:
    # Avoid both six-digit rounding in OGM and binary float noise in the midpoint.
    return str(int(value)) if value == value.to_integral_value() else str(value)


def image_url(text):
    try:
        url = urlsplit(text)
        return bool(
            url.scheme == "https"
            and url.hostname
            and not re.search(r"[\s\\]", text)
            and (url.port is None or url.port > 0)
        )
    except ValueError:
        return False


def derive(values, old, errors, warnings):
    """Process only changed inputs. A supplied override always wins."""
    if "dct_language_sm" in values and (
        values["dct_language_sm"] is None or values["dct_language_sm"] != old.get("dct_language_sm")
    ):
        codes, labels = [], []
        for raw in values["dct_language_sm"] or []:
            language = LANGUAGES.get(raw.strip().casefold())
            if language:
                code, label = language
                codes.append(code)
                labels.append(label)
            else:
                codes.append(raw)
                warnings.append("Language: unrecognized ISO 639-2 value")
        values["dct_language_sm"] = codes if values["dct_language_sm"] is not None else None
        values["b1g_language_sm"] = labels or None

    def automatic(name):
        return name not in values and (not old.get(name) or old.get(DERIVED_FLAGS[name]))

    if "gbl_dateRange_drsim" in values and values["gbl_dateRange_drsim"] != old.get(
        "gbl_dateRange_drsim"
    ):
        try:
            expanded = years(values["gbl_dateRange_drsim"] or [])
            if automatic("gbl_indexYear_im"):
                values["gbl_indexYear_im"] = expanded or None
        except ValueError:
            errors.append("gbl_dateRange_drsim: enter ascending YYYY-YYYY ranges")
    if "dcat_bbox" in values and values["dcat_bbox"] != old.get("dcat_bbox"):
        try:
            if values["dcat_bbox"] is None:
                if automatic("dcat_centroid"):
                    values["dcat_centroid"] = None
            else:
                w, s, e, n = box(values["dcat_bbox"])
                if automatic("dcat_centroid"):
                    mid = (w + e) / 2 if w <= e else ((w + e) / 2 + 360) % 360 - 180
                    values["dcat_centroid"] = f"{coordinate((s + n) / 2)},{coordinate(mid)}"
        except ValueError:
            errors.append("dcat_bbox: enter valid west,south,east,north coordinates")
    if (text := values.get("locn_geometry")) and text != old.get("locn_geometry"):
        try:
            if text.lstrip().upper().startswith("ENVELOPE"):
                box(text)
            else:
                geom = from_wkt(text)
                if (
                    geom.geom_type not in ("Polygon", "MultiPolygon")
                    or geom.is_empty
                    or not geom.is_valid
                    or any(
                        not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in get_coordinates(geom)
                    )
                ):
                    raise ValueError
        except ValueError, GEOSException:
            errors.append("locn_geometry: enter valid WGS84 ENVELOPE, POLYGON or MULTIPOLYGON")
    for name, choices in CHOICES.items():
        value = values.get(name)
        if name == "dct_accessRights_s" and not values.get(name, old.get(name)):
            warnings.append("Access Rights: missing")
        if value and any(v not in choices for v in (value if isinstance(value, list) else [value])):
            warnings.append(f"{LABELS[name]}: outside the controlled vocabulary")
    for name, pattern in {
        "b1g_creatorID_sm": r"https?://id\.worldcat\.org/fast/\d+/?",
        "b1g_geonames_sm": r"https?://(?:(?:www|sws)\.)?geonames\.org/[0-9]+(?:[/?#]\S*)?",
        "b1g_dct_conformsTo_sm": r"(?:https?://|urn:)\S+",
        "dct_license_sm": r"[a-z][-+.a-z0-9]*:\S+",
        "gbl_fileSize_s": r"\d+(?:\.\d+)?\s*(?:[kmgtp]?i?b|bytes?)",
    }.items():
        value = values.get(name)
        if value and any(
            not re.fullmatch(pattern, v, re.I)
            for v in (value if isinstance(value, list) else [value])
        ):
            warnings.append(f"{LABELS[name]}: review the supplied format")
    if (image := values.get("b1g_image_ss")) and not image_url(image):
        warnings.append("B1G Image: expected an HTTPS image URL")
    if issued := values.get("dct_issued_s"):
        try:
            if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", issued):
                raise ValueError
            date.fromisoformat(issued + {4: "-01-01", 7: "-01", 10: ""}[len(issued)])
        except ValueError:
            warnings.append("Date Issued: expected YYYY, YYYY-MM or YYYY-MM-DD")
    if value := values.get("dcat_centroid"):
        try:
            lat, lon = map(float, value.split(","))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except ValueError:
            warnings.append("Centroid: expected latitude,longitude")
    for item in values.get("b1g_dcat_spatialResolutionInMeters_sm") or []:
        try:
            if not math.isfinite(float(item)) or float(item) <= 0:
                raise ValueError
        except ValueError:
            warnings.append("Spatial resolution: expected positive meters")
            break
    if len(values.get("gbl_indexYear_im") or []) > 500:
        warnings.append("Index Year: review unusually large year list")
    if any(value not in MEDIATORS for value in values.get("b1g_dct_mediator_sm") or []):
        warnings.append("Mediator: institution is outside the participating library list")
    for name in sorted(RELATIONSHIPS):
        if values.get("id") in (values.get(name) or []):
            warnings.append(f"{LABELS[name]}: self-reference")
    dates = [values.get(k, old.get(k)) for k in ("b1g_dateAccessioned_dt", "b1g_dateRetired_dt")]
    if all(dates) and str(dates[1]) < str(dates[0]):
        warnings.append("Date Retired precedes Date Accessioned")


def stored_value(name, value):
    if value and PROFILE.get(name, {}).get("control") == "Date picker" and isinstance(value, str):
        return datetime.fromisoformat(value)
    return value


def export_warnings(metadata, links):
    missing = [
        f["label"]
        for name, f in PROFILE.items()
        if f["ogm"]
        and name not in {"gbl_mdVersion_s", "dct_format_s", "dct_references_s"}
        and not metadata.get(name)
    ]
    if not links:
        missing.append("Distributions")
    if sum(link["distribution_type_id"] == 8 for link in links) == 1 and not metadata.get(
        "dct_format_s"
    ):
        missing.append("Format")
    if (
        metadata.get("dct_accessRights_s")
        and metadata["dct_accessRights_s"] not in CHOICES["dct_accessRights_s"]
    ):
        missing.append("Access Rights")
    return missing
