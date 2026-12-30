"""GEOMGv1 primary column names, in the supplied export's order.

Code and Publication State are editable. Other legacy administration stays in evidence.
"""

import csv
import json
import re
from datetime import datetime
from typing import Literal

from app.resources.profile import LABELS as PROFILE_LABELS

Format = Literal["labels", "technical"]
# Continue to recognize geomg-v1 when importing existing spreadsheets.
ENCODINGS = {"labels": "geomg-v2", "geomg": "geomg-v1", "technical": "apostrophe-v1"}

PRIMARY = {
    "Title": "dct_title_s",
    "Alternative Title": "dct_alternative_sm",
    "Description": "dct_description_sm",
    "Display Note": "gbl_displayNote_sm",
    "Creator": "dct_creator_sm",
    "Creator ID": "b1g_creatorID_sm",
    "Publisher": "dct_publisher_sm",
    "Provider": "schema_provider_s",
    "Resource Class": "gbl_resourceClass_sm",
    "Resource Type": "gbl_resourceType_sm",
    "Subject": "dct_subject_sm",
    "Theme": "dcat_theme_sm",
    "Keyword": "dcat_keyword_sm",
    "Language": "dct_language_sm",
    "B1G Language": "b1g_language_sm",
    "Local Collection": "b1g_localCollectionLabel_sm",
    "Temporal Coverage": "dct_temporal_sm",
    "Date Issued": "dct_issued_s",
    "Index Year": "gbl_indexYear_im",
    "Date Range": "gbl_dateRange_drsim",
    "Spatial Coverage": "dct_spatial_sm",
    "Bounding Box": "dcat_bbox",
    "Geometry": "locn_geometry",
    "Centroid": "dcat_centroid",
    "GeoNames": "b1g_geonames_sm",
    "Coordinate Reference System": "b1g_dct_conformsTo_sm",
    "Spatial Resolution in Meters": "b1g_dcat_spatialResolutionInMeters_sm",
    "Georeferenced": "gbl_georeferenced_b",
    "Provenance": "b1g_dct_provenance_sm",
    "Format": "dct_format_s",
    "File Size": "gbl_fileSize_s",
    "B1G Image": "b1g_image_ss",
    "Member Of": "pcdm_memberOf_sm",
    "Is Part Of": "dct_isPartOf_sm",
    "Source": "dct_source_sm",
    "Is Version Of": "dct_isVersionOf_sm",
    "Replaces": "dct_replaces_sm",
    "Is Replaced By": "dct_isReplacedBy_sm",
    "Relation": "dct_relation_sm",
    "Rights": "dct_rights_sm",
    "License": "dct_license_sm",
    "Rights Holder": "dct_rightsHolder_sm",
    "Access Rights": "dct_accessRights_s",
    "ID": "id",
    "Identifier": "dct_identifier_sm",
    "WxS Identifier": "gbl_wxsIdentifier_s",
}
EVIDENCE = {
    "Website Platform",
    "Endpoint URL",
    "Endpoint Description",
    "Is Harvested",
    "Last Harvested",
    "Accrual Method",
    "Accrual Periodicity",
    "Harvest Workflow",
    "Created At",
    "Updated At",
    "Date Accessioned",
    "Date Retired",
    "Suppressed Record",
    "Deprioritized",
    "Mediator",
    "Access",
    "Tags",
    "Admin Note",
}
EXTRA = {
    "Code": "b1g_code_s",
    "Publication State": "publication_state",
    "Source ID": "source_id",
    "Metadata Version": "gbl_mdVersion_s",
    "Provenance Statement": "b1g_dct_provenanceStatement_sm",
    "Legacy Spatial Resolution": "b1g_dcat_spatialResolutionInMeters_s",
    "Set ID": "set_id",
    "Lock Version": "lock_version",
    "Distributions": "distributions",
    "CSV Encoding": "_csv_encoding",
}
ALIASES = (
    {
        label: name
        for name, label in PROFILE_LABELS.items()
        if name not in {"b1g_publication_state_s", "dct_references_s", "b1g_access_s"}
    }
    | PRIMARY
    | EXTRA
)
EVIDENCE -= ALIASES.keys()
LABELS = {name: label for label, name in ALIASES.items()}


def field_name(label):
    if label == "b1g_publication_state_s":
        return "publication_state"
    if label.endswith("__clear"):
        return ALIASES.get(label[:-7], label[:-7]) + "__clear"
    if label in LABELS:
        return label
    return ALIASES.get(label, LEGACY_PUBLICATION_FIELDS.get(label, label))


# Legacy schema fields excluded from descriptive publication requirements.
LEGACY_PUBLICATION_FIELDS = {
    "b1g_code_s": "Code",
    "b1g_dateAccessioned_s": "Date Accessioned",
    "b1g_dct_accrualMethod_s": "Accrual Method",
    "b1g_publication_state_s": "Publication State",
}


# Only decode sequences that safe_text can produce. An apostrophe before
# ordinary text (e.g. '90s) is part of an edited cell, even in a marked export.
ESCAPED_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n", "'")


def list_cell(value, name, heading, encoding, kind):
    """Read standard pipe lists and preserve older files' per-column formats."""
    technical = heading not in ALIASES and name != "gbl_dateRange_drsim"
    legacy_array = value.startswith("[") and (
        encoding == ENCODINGS["geomg"] or heading == "gbl_dateRange_drsim"
    )
    if name == "distributions" or technical or legacy_array:
        parsed = json.loads(value)
        if not isinstance(parsed, list):
            raise ValueError("use a JSON array")
        return parsed

    parts = pipe_values(value, marked=encoding == ENCODINGS["labels"])
    if kind == "integer_list":
        try:
            return [int(part) for part in parts]
        except ValueError:
            raise ValueError("Use whole numbers separated by |, such as 1898|1899.") from None
    return parts


def pipe_values(value, *, marked):
    """Marked exports quote individual values containing literal pipes or line breaks."""
    if marked:
        if value == r"\0":
            return []
        if value.startswith('"'):
            try:
                return next(csv.reader([value], delimiter="|", strict=True))
            except csv.Error:
                raise ValueError("Check the quotes around pipe-separated values.") from None
    parts = value.split("|")
    if any(not part.strip() for part in parts):
        raise ValueError("Remove empty values between pipes.")
    return parts


def decode_cell(value):
    if len(value) >= 2 and value[0] == "'" and value[1] in ESCAPED_PREFIXES:
        return value[1:]
    return value


DATE_COLUMNS = ("b1g_dateAccessioned_dt", "b1g_dateRetired_dt", "dct_issued_s")
SPREADSHEET_DATE = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?: (\d{1,2}):(\d{2})(?::(\d{2}))?)?"
)


def spreadsheet_date(name, value, stored=None):
    """Restore ISO dates that Excel or Google Sheets saved as month/day/year.

    Return other text unchanged so normal validation can accept, warn or reject it.
    """
    match = SPREADSHEET_DATE.fullmatch(value.strip())
    if not match or value == stored:
        return value
    month, day, year, hour, minute, second = match.groups()
    try:
        parsed = datetime(
            int(year) + (2000 if len(year) == 2 else 0),
            int(month),
            int(day),
            int(hour or 0),
            int(minute or 0),
            int(second or 0),
        )
    except ValueError:
        return value
    if name == "dct_issued_s":
        if hour:
            return value
        if len(year) == 2:
            # The century is ambiguous for historical items unless the saved date settles it.
            same = re.fullmatch(rf"\d\d{year}-{parsed:%m-%d}", stored or "")
            return stored if same else value
        return parsed.date().isoformat()
    # Excel drops seconds. Keep the saved timestamp when nothing else changed.
    if stored and not second and stored.replace(second=0, microsecond=0) == parsed:
        return stored.isoformat()
    return parsed.isoformat()


def crosswalk(columns):
    legacy = {label: name for name, label in LEGACY_PUBLICATION_FIELDS.items()}
    rules = {
        "id": "Required Resource ID for create and update",
        "dct_title_s": "Required for publication only. Blank clears a draft title.",
        "publication_state": (
            "Also accepts b1g_publication_state_s. Use draft, published, unpublished or retired. "
            "Blank keeps the current state or defaults to draft on create."
        ),
        "set_id": (
            "For existing IDs, enter the destination Set ID to move, (none) to make the "
            "Resource standalone, or leave blank to keep the current Set."
        ),
        "source_id": "Match the Set’s Source if assigned. Use (none) to clear a standalone Source.",
        "gbl_mdVersion_s": "Generated as Aardvark for OGM export.",
        "_csv_encoding": "Keep this marker when editing an exported file",
        "distributions": "Ordered JSON list. A blank cell removes all links on update",
    }
    for label in columns:
        name = field_name(label)
        rule = rules.get(name, "Editable metadata. A blank cell clears the value on update")
        yield label, name, rule
        if (alias := LABELS.get(name)) and alias != label:
            yield alias, name, f"Legacy heading for {label}"
    yield "Distributions", "distributions", rules["distributions"]
    yield "B1G Language", "b1g_language_sm", "Derived from Language. Legacy input ignored."
    for label in sorted(EVIDENCE):
        yield (
            label,
            legacy.get(label, ""),
            "Historical upload evidence. Current administration uses separate staff commands.",
        )
