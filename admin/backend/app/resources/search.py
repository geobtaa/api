"""Shared, authorized Resource predicates for results, facets, and export."""

import json
import re
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import (
    ARRAY,
    Date,
    Integer,
    String,
    and_,
    case,
    cast,
    column,
    func,
    null,
    or_,
    select,
    table,
    text,
    true,
)

from app.domain import DomainError
from app.persistence import actors
from app.resources.models import evidence, imports, resources
from app.sets.models import sets
from app.sets.service import set_scope

FILTER_DESCRIPTION = (
    "JSON filter map. adv_q accepts ordered {op, f, q} rows. AND starts a group, "
    "OR adds an alternative, NOT excludes globally. Use exact: true for a facet value "
    "or from/to instead of q for dates or year_range. "
    "Other keys are facets. Each field accepts a value array (include any), or an object with "
    'include/exclude arrays and operator "or" (default) or "and" for includes. '
    "Fields combine with AND; exclusions retain missing metadata. "
    "Date fields also accept {from: YYYY-MM-DD, to: YYYY-MM-DD} inclusive ranges."
)

FACETS = {
    "imports": ("Import Batch", "import_id"),
    "publication": ("Publication Status", "publication_state"),
    "code": ("Code", "b1g_code_s"),
    "resource_class": ("Resource Class", "gbl_resourceClass_sm"),
    "resource_type": ("Resource Type", "gbl_resourceType_sm"),
    "is_harvested": ("Is harvested", "b1g_isHarvested_b"),
    "last_harvested": ("Last harvested", "b1g_lastHarvested_dt"),
    "accrual_method": ("Accrual method", "b1g_dct_accrualMethod_s"),
    "accrual_periodicity": ("Accrual periodicity", "b1g_dct_accrualPeriodicity_s"),
    "website_platform": ("Website platform", "b1g_websitePlatform_s"),
    "endpoint_description": ("Endpoint description", "b1g_dcat_endpointDescription_s"),
    "harvest_workflow": ("Harvest workflow", "b1g_harvestWorkflow_s"),
    "date_accessioned": ("Date Accessioned", "b1g_dateAccessioned_dt"),
    "date_retired": ("Date Retired", "b1g_dateRetired_dt"),
    "date_created": ("Date Created", "date_created_dtsi"),
    "access": ("Access Rights", "dct_accessRights_s"),
    "creator": ("Creator", "dct_creator_sm"),
    "publisher": ("Publisher", "dct_publisher_sm"),
    "local_collection": ("Local Collection", "b1g_localCollectionLabel_sm"),
    "georeferenced": ("Georeferenced", "gbl_georeferenced_b"),
    "map_overlay": ("Map Overlay", "annotated"),
    "time_period": ("Time Period", "gbl_indexYear_im"),
    "keyword": ("Keyword", "dcat_keyword_sm"),
    "provider": ("Provider", "schema_provider_s"),
    "place": ("Place", "dct_spatial_sm"),
    "subject": ("Subject", "dct_subject_sm"),
    "theme": ("Theme", "dcat_theme_sm"),
    "language": ("Language", "dct_language_sm"),
    "format": ("Format", "dct_format_s"),
    "year": ("Year", "gbl_indexYear_im"),
    "set": ("Set", "set_id"),
    "source": ("Source ID", "source_id"),
}

# Keep the old operational keys readable in saved links, but omit them from the builder.
BUILDER_FACETS = (
    "imports",
    "code",
    "date_accessioned",
    "date_created",
    "date_retired",
    "publication",
    "access",
    "creator",
    "format",
    "georeferenced",
    "keyword",
    "language",
    "local_collection",
    "map_overlay",
    "place",
    "provider",
    "publisher",
    "resource_class",
    "resource_type",
    "subject",
    "theme",
    "time_period",
    "year",
    "set",
    "source",
)
TEXT_FIELDS = {"id": "id", "title": "dct_title_s", "description": "dct_description_sm"}
# Stored counterparts of the Geoportal's keyword metadata and weighted search fields.
KEYWORD_COLUMNS = (
    *TEXT_FIELDS.values(),
    "dct_alternative_sm",
    "dct_creator_sm",
    "dct_subject_sm",
    "dcat_keyword_sm",
    "dct_publisher_sm",
    "schema_provider_s",
    "dct_spatial_sm",
    "dcat_theme_sm",
    "gbl_resourceClass_sm",
    "gbl_resourceType_sm",
    "b1g_localCollectionLabel_sm",
    "gbl_displayNote_sm",
    "dct_identifier_sm",
    "dct_temporal_sm",
    "dct_issued_s",
    "gbl_indexYear_im",
    "gbl_dateRange_drsim",
    "dct_format_s",
    "b1g_geodcat_spatialResolutionAsText_sm",
    "b1g_dcat_spatialResolutionInMeters_s",
    "b1g_dct_conformsTo_sm",
    "b1g_dct_provenance_sm",
    "b1g_dct_provenanceStatement_sm",
    "dct_rights_sm",
    "dct_license_sm",
    "b1g_code_s",
    "b1g_adminTags_sm",
    "dct_language_sm",
    "b1g_language_sm",
    "dct_accessRights_s",
)
TIME_PERIODS = (
    (1500, "1400s-earlier"),
    (1600, "1500s"),
    (1700, "1600s"),
    (1800, "1700s"),
    (1850, "1800-1849"),
    (1900, "1850-1899"),
    (1950, "1900-1949"),
    (2000, "1950-1999"),
    (2005, "2000-2004"),
    (2010, "2005-2009"),
    (2015, "2010-2014"),
    (2020, "2015-2019"),
    (2025, "2020-2024"),
)
BOOLEAN_FACETS = {"is_harvested", "georeferenced", "map_overlay"}
DATE_FACETS = {"last_harvested", "date_accessioned", "date_retired", "date_created"}


async def has_overlays(connection):
    # The shared catalog can include Geoportal annotations. Standalone GEOMG does not.
    return await connection.scalar(
        text("SELECT has_table_privilege(to_regclass('resource_allmaps'), 'SELECT')")
    )


async def check_fields(connection, filters, field=None):
    filters = filters or {}
    if (
        field == "map_overlay"
        or "map_overlay" in filters
        or any(row["f"] == "map_overlay" for row in filters.get("adv_q", []))
    ) and not await has_overlays(connection):
        raise DomainError(
            422,
            "invalid_filters",
            "Map Overlay data is unavailable in this catalog. Remove that condition and retry.",
        )


def facet_column(field):
    if field == "map_overlay":
        overlays = table(
            "resource_allmaps", column("id"), column("resource_id"), column("annotated")
        )
        latest = (
            select(overlays.c.annotated)
            .where(overlays.c.resource_id == resources.c.id)
            .order_by(overlays.c.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        return func.coalesce(latest, False)
    if field == "language":
        return func.coalesce(
            func.nullif(resources.c.b1g_language_sm, []), resources.c.dct_language_sm
        )

    if field == "time_period":
        year = resources.c.gbl_indexYear_im[1]
        return case(
            (year.is_(None), None),
            *((year < end, label) for end, label in TIME_PERIODS),
            else_="2025-present",
        )
    if field == "source":
        return func.coalesce(sets.c.source_id, resources.c.standalone_source_id).label("source_id")
    if field == "imports":
        local_import = (
            select(cast(evidence.c.import_id, String))
            .where(evidence.c.resource_id == resources.c.id)
            .scalar_subquery()
        )
        return func.coalesce(func.nullif(resources.c.import_id, ""), local_import)
    if field == "date_created":
        return func.coalesce(
            resources.c.date_created_dtsi, func.timezone("UTC", resources.c.created_at)
        )
    if field in {"date_accessioned", "date_retired"}:
        suffix = "Accessioned" if field == "date_accessioned" else "Retired"
        return func.coalesce(
            resources.c[f"b1g_date{suffix}_dt"], resources.c[f"b1g_date{suffix}_s"]
        )
    return resources.c[FACETS[field][1]]


class FacetDefinition(BaseModel):
    field: str
    label: str


class FacetValue(BaseModel):
    value: str
    label: str
    count: int
    timestamp: datetime | None = None


FacetSort = Literal["count_desc", "count_asc", "alpha_asc", "alpha_desc", "recent"]


class FacetPage(BaseModel):
    field: str
    label: str
    items: list[FacetValue]
    more: bool
    offset: int
    total: int


def validate_clauses(clauses):
    if not isinstance(clauses, list):
        raise ValueError()
    for row in clauses:
        if not isinstance(row, dict) or row.get("op") not in {"AND", "OR", "NOT"}:
            raise ValueError()
        field = row.get("f")
        if field == "year_range":
            bounds = {k: v for k, v in row.items() if k not in {"op", "f"}}
            if not bounds or bounds.keys() - {"from", "to"}:
                raise ValueError()
            parse_filters({"year": list(bounds.values())})
            if int(bounds.get("from", -(2**31))) > int(bounds.get("to", 2**31 - 1)):
                raise ValueError()
            continue
        if field in DATE_FACETS:
            bounds = {k: v for k, v in row.items() if k not in {"op", "f"}}
            if not bounds.keys() & {"from", "to"}:
                raise ValueError()
            parse_filters({field: bounds})
            continue
        if field not in FACETS and field not in TEXT_FIELDS and field != "all_fields":
            raise ValueError()
        term = row.get("q")
        if (
            set(row) - {"op", "f", "q", "exact"}
            or not isinstance(term, str)
            or "\0" in term
            or (not term.strip() and not (field == "source" and row.get("exact")))
            or not isinstance(row.get("exact", False), bool)
        ):
            raise ValueError()
        if row.get("exact") or field in BOOLEAN_FACETS or field == "year":
            if field not in FACETS:
                raise ValueError()
            parse_filters({field: [term]})


def parse_filters(raw):
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw or {}
        if not isinstance(value, dict) or set(value) - FACETS.keys() - {"adv_q"}:
            raise ValueError()
        for name, selection in value.items():
            if name == "adv_q":
                validate_clauses(selection)
                continue
            if isinstance(selection, dict) and ({"from", "to"} & selection.keys()):
                if name not in DATE_FACETS or set(selection) - {"from", "to"}:
                    raise ValueError()
                for boundary in selection.values():
                    if not isinstance(boundary, str) or not re.fullmatch(
                        r"\d{4}-\d{2}-\d{2}", boundary
                    ):
                        raise ValueError()
                    if date.fromisoformat(boundary) == date.max:
                        raise ValueError()
                if selection.get("from", "0000") > selection.get("to", "9999"):
                    raise ValueError()
                continue
            if isinstance(selection, dict):
                if set(selection) - {"include", "exclude", "operator"} or selection.get(
                    "operator", "or"
                ) not in {"or", "and"}:
                    raise ValueError()
                include, exclude = selection.get("include", []), selection.get("exclude", [])
                if not isinstance(include, list) or not isinstance(exclude, list):
                    raise ValueError()
                values = include + exclude
                if any(item in exclude for item in include):
                    raise ValueError()
            else:
                values = selection
            if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                raise ValueError()
            if name in DATE_FACETS:
                for item in values:
                    date.fromisoformat(item)
            if name in BOOLEAN_FACETS and set(values) - {"true", "false"}:
                raise ValueError()
            if name == "source" and any(
                item != "" and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item) for item in values
            ):
                raise ValueError()
            if name == "year":
                for item in values:
                    if not item.lstrip("-").isdigit() or not -(2**31) <= int(item) < 2**31:
                        raise ValueError()
            if name == "set" and any(
                not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item) for item in values
            ):
                raise ValueError()
        return value
    except (ValueError, TypeError, AttributeError) as exc:
        raise DomainError(
            422,
            "invalid_filters",
            "Check search fields, operators and values. Use valid date ranges and remove "
            "overlapping inclusions and exclusions, or clear the search and try again.",
        ) from exc


def resource_visible(actor):
    assigned = resources.c.set_id.is_not(None) & set_scope(actor)
    if actor.kind != "user":
        return assigned & resources.c.deleted_at.is_(None)
    unassigned = resources.c.set_id.is_(None)
    if "resources:intake-manage" not in actor.permissions:
        unassigned &= resources.c.created_by_actor_id.in_(
            select(actors.c.id).where(
                actors.c.kind == actor.kind, actors.c.subject_key == actor.actor_id
            )
        )
    return (assigned | unassigned) & resources.c.deleted_at.is_(None)


def searchable_text(column):
    if isinstance(column.type, ARRAY):
        return func.array_to_string(column, "\x1f")
    return column


def text_match(field, query):
    if field == "publication":
        return func.lower(facet_column(field)) == query.strip().lower()
    if field == "all_fields":
        column = func.concat_ws(
            "\x1f",
            *(searchable_text(resources.c[key]) for key in KEYWORD_COLUMNS),
        )
    elif field == "language":
        column = func.concat_ws(
            "\x1f",
            searchable_text(resources.c.dct_language_sm),
            searchable_text(resources.c.b1g_language_sm),
        )
    elif field in TEXT_FIELDS:
        column = searchable_text(resources.c[TEXT_FIELDS[field]])
    else:
        column = searchable_text(facet_column(field))
    # Match words across metadata, preserving quoted phrases and literal ID punctuation.
    terms = re.findall(r'"([^"]+)"|(\S+)', query)
    match = and_(*(column.icontains(phrase or word, autoescape=True) for phrase, word in terms))
    if field == "all_fields":
        literal = query.strip().strip('"')
        # Short words and years can occur by chance inside UUIDs. The dedicated
        # Import ID field also supports partial values.
        match |= func.lower(facet_column("imports")) == literal.lower()
        if re.fullmatch(r"[0-9]{4}", literal):
            match |= year_range({"from": literal, "to": literal})
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", literal):
            try:
                day = date.fromisoformat(literal)
            except ValueError:
                return match
            match |= cast(facet_column("date_accessioned"), Date) == day
    return match


def year_range(bounds):
    # Both bounds must match the same index year or overlap the same coverage interval.
    lower = int(bounds.get("from", -(2**31)))
    upper = int(bounds.get("to", 2**31 - 1))
    year = func.unnest(resources.c.gbl_indexYear_im).column_valued("indexed_year")
    coverage = func.unnest(resources.c.gbl_dateRange_drsim).column_valued("coverage")
    ends = func.regexp_match(coverage, r"^\[?([0-9]{4})(-| TO )([0-9]{4})\]?$", type_=ARRAY(String))
    return or_(
        select(1).where(year.between(lower, upper)).exists(),
        select(1).where(cast(ends[1], Integer) <= upper, cast(ends[3], Integer) >= lower).exists(),
    )


def date_range(name, bounds):
    column = facet_column(name)
    conditions = []
    if "from" in bounds:
        conditions.append(column >= date.fromisoformat(bounds["from"]))
    if "to" in bounds:
        conditions.append(column < date.fromisoformat(bounds["to"]) + timedelta(days=1))
    return and_(*conditions)


def match_values(name, values, operator="or"):
    column = facet_column(name)
    if name == "language":
        # Older links contain ISO codes. The builder suggests the corresponding labels.
        column = func.array_cat(
            resources.c.dct_language_sm,
            resources.c.b1g_language_sm,
            type_=resources.c.dct_language_sm.type,
        )
    if name == "source":
        choices = [column.is_(None) if value == "" else column == value for value in values]
        return and_(*choices) if operator == "and" else or_(*choices)
    if name in DATE_FACETS:
        column = cast(column, Date)
        values = [date.fromisoformat(value) for value in values]
    elif name in BOOLEAN_FACETS:
        values = [value == "true" for value in values]
    elif name == "year":
        values = [int(value) for value in values]
    if isinstance(column.type, ARRAY):
        return column.op("@>" if operator == "and" else "&&")(values)
    if operator == "and":
        return and_(*(column == item for item in values))
    return column.in_(values)


def advanced_conditions(rows):
    # Geoportal grouping: A AND B OR C means A AND (B OR C). NOT is global.
    groups = []
    for row in rows:
        field = row["f"]
        if field == "year_range":
            match = year_range(row)
        elif field in DATE_FACETS:
            match = date_range(field, row)
        elif row.get("exact") or field in BOOLEAN_FACETS or field == "year":
            match = match_values(field, [row["q"]])
        else:
            match = text_match(field, row["q"])
        if row["op"] == "NOT":
            yield match.is_not(True)
        elif row["op"] == "OR" and groups:
            groups[-1].append(match)
        else:
            groups.append([match])
    for group in groups:
        yield or_(*group)


def predicate(actor, q="", set_id=None, filters=None, ids=None):
    condition = resource_visible(actor)
    if q.strip():
        condition &= text_match("all_fields", q)
    if set_id:
        condition &= resources.c.set_id == set_id
    if ids:
        condition &= resources.c.id.in_(ids)
    for name, selection in parse_filters(filters).items():
        if name == "adv_q":
            for clause in advanced_conditions(selection):
                condition &= clause
            continue
        if isinstance(selection, dict) and ({"from", "to"} & selection.keys()):
            condition &= date_range(name, selection)
            continue
        include = selection.get("include", []) if isinstance(selection, dict) else selection
        exclude = selection.get("exclude", []) if isinstance(selection, dict) else []
        operator = selection.get("operator", "or") if isinstance(selection, dict) else "or"
        if include:
            condition &= match_values(name, include, operator)
        if exclude:
            # SQL NULL means no matching metadata, so it must survive exclusion.
            condition &= match_values(name, exclude).is_not(True)
    return condition


async def facets(
    engine,
    actor,
    field,
    q="",
    set_id=None,
    filters=None,
    term="",
    offset=0,
    limit=20,
    sort: FacetSort = "count_desc",
):
    if field not in FACETS:
        raise DomainError(422, "invalid_facet", "Choose a supported facet")
    selected = parse_filters(filters)
    # Disjunctive faceting: retain other fields but exclude this facet's selections.
    selected.pop(field, None)
    column = facet_column(field)
    if field in DATE_FACETS:
        column = cast(column, Date)
    value = (
        func.coalesce(column, "")
        if field == "source"
        else func.unnest(column)
        if isinstance(column.type, ARRAY)
        else column
    )
    source = (
        select(
            resources.c.id,
            cast(value, String).label("value"),
            sets.c.title.label("set_title"),
            (
                select(imports.c.created_at)
                .join(evidence, evidence.c.import_id == imports.c.id)
                .where(evidence.c.resource_id == resources.c.id)
                .scalar_subquery()
                if field == "imports"
                else cast(null(), imports.c.created_at.type)
            ).label("imported_at"),
        )
        .outerjoin(sets, resources.c.set_id == sets.c.set_id)
        .where(predicate(actor, q, set_id, selected))
        .subquery()
    )
    label = (
        source.c.set_title
        if field == "set"
        else case((source.c.value == "", "Unmapped"), else_=source.c.value)
        if field == "source"
        else case((source.c.value == "true", "Yes"), else_="No")
        if field in BOOLEAN_FACETS
        else source.c.value
    )
    query = select(
        source.c.value,
        label.label("label"),
        func.count(func.distinct(source.c.id)).label("count"),
        func.max(source.c.imported_at).label("timestamp"),
    ).where(source.c.value.is_not(None))
    if field != "source":
        query = query.where(source.c.value != "")
    if term:
        matches = label.icontains(term, autoescape=True)
        if field == "set":
            matches |= source.c.value.icontains(term, autoescape=True)
        query = query.where(matches)
    grouped = query.group_by(source.c.value, label).cte("facet_counts")
    ordering = {
        "count_desc": grouped.c.count.desc(),
        "count_asc": grouped.c.count.asc(),
        "alpha_asc": grouped.c.label.asc(),
        "alpha_desc": grouped.c.label.desc(),
        "recent": grouped.c.timestamp.desc().nulls_last()
        if field == "imports"
        else grouped.c.value.desc(),
    }
    # Return total and page from one statement/snapshot, including empty pages.
    totals = select(func.count().label("total")).select_from(grouped).subquery()
    page = (
        select(grouped)
        .order_by(ordering[sort], grouped.c.label, grouped.c.value)
        .offset(offset)
        .limit(limit + 1)
        .subquery()
    )
    query = select(totals.c.total, page).select_from(totals.outerjoin(page, true()))
    page_order = {
        "count_desc": page.c.count.desc(),
        "count_asc": page.c.count.asc(),
        "alpha_asc": page.c.label.asc(),
        "alpha_desc": page.c.label.desc(),
        "recent": page.c.timestamp.desc().nulls_last()
        if field == "imports"
        else page.c.value.desc(),
    }
    query = query.order_by(page_order[sort], page.c.label, page.c.value)
    async with engine.connect() as connection:
        await check_fields(connection, selected, field)
        rows = (await connection.execute(query)).mappings().all()
    items = [
        dict(
            value=row["value"],
            label=row["label"],
            count=row["count"],
            timestamp=row["timestamp"] if field == "imports" else None,
        )
        for row in rows
        if row["value"] is not None
    ]
    return {
        "field": field,
        "label": FACETS[field][0],
        "items": items[:limit],
        "more": len(items) > limit,
        "offset": offset,
        "total": rows[0]["total"],
    }
