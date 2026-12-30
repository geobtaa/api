"""Batched CSV mutations and streaming, scoped Resource exchange."""

import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from itertools import chain
from typing import Any, Literal, get_args
from uuid import UUID, uuid4, uuid5

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import bindparam, delete, func, insert, select, text, update

from app.activity import activity
from app.csv_exchange import CsvInput, chunks
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources import csv_format, distribution_csv, editor, service, source_membership
from app.resources.models import distributions, evidence, imports, resources
from app.resources.profile import (
    DERIVED_FLAGS,
    EDITABLE,
    LABELS,
    PROFILE,
    derivation_flags,
    stored_value,
)
from app.resources.projection import queue_projections
from app.resources.relationships import warn_unresolved
from app.resources.schemas import (
    RESOURCE_ID_PATTERN,
    DistributionEdit,
    PublicationState,
    ResourceUpdate,
)
from app.resources.search import resource_visible
from app.resources.validation import TYPES, normalize
from app.sets import membership
from app.sets.models import commands, sets
from app.sets.schemas import SetID
from app.sets.service import authorize as authorize_sets
from app.sets.service import get_set, set_scope, visible
from app.sources.models import sources as source_table

# Existing retired rows can be read back from an export, never newly retired.
CSV_STATES = (*get_args(PublicationState), "retired")
# Set ID sentinel that makes an existing Resource standalone. A blank Set ID keeps the
# current Set. Parentheses are not valid in Set IDs, so this never names a real Set.
CLEAR_SET = "(none)"
STANDALONE = {
    "set_id": None,
    "title": None,
    "source_id": None,
    "lock_version": None,
    "status": None,
}


def wanted_set(requested):
    """Map a requested Set ID cell to its destination; None means standalone."""
    return None if requested == CLEAR_SET else requested


class CsvRequest(CsvInput):
    set_id: SetID | None = Field(
        default=None,
        description="Set for new Resources. Scopes updates and explicit moves into this Set.",
    )
    mode: Literal["upsert", "create", "update", "add_links", "replace_links"] = "upsert"


class CsvCommit(CsvRequest):
    preview_hash: str = Field(pattern="^[a-f0-9]{64}$")
    confirmed: bool


class DistributionSummary(BaseModel):
    added: int
    removed: int
    relabeled: int
    reordered: bool


class CsvRow(BaseModel):
    row: int
    resource_id: str
    outcome: str
    values: dict[str, Any]
    supplied_fields: list[str]
    clear_fields: list[str]
    errors: list[str]
    set_id: str | None = None
    input_rows: list[int] = []
    link_changes: DistributionSummary | None = None
    warnings: list[str]
    changes: dict[str, dict[str, Any]]


class CsvPreview(BaseModel):
    batch_id: UUID | None = None
    preview_hash: str
    ready: int
    items: list[CsvRow]
    field_labels: dict[str, str] = Field(
        default_factory=lambda: {
            **LABELS,
            "publication_state": "Publication State",
            "distributions": "Distributions",
        }
    )


def fields(actor):
    return {
        **{field["name"]: field for field in editor.contract(actor)["fields"]},
        "source_id": {"name": "source_id", "kind": "text"},
    }


def parse_rows(source, command, actor, *, saved_upload=False):
    """Yield parsed CSV rows without retaining the whole file; duplicate checks are separate."""
    csv.field_size_limit(sys.maxsize)
    definitions = fields(actor)
    template = columns(actor, "technical")
    allowed = set(template) | {
        "lock_version",  # Accept and ignore this column from older Resource exports.
        "publication_state",
        "distributions",
        "gbl_mdVersion_s",
        "b1g_language_sm",
    }
    allowed |= {name + "__clear" for name in [*definitions, "distributions"]}
    try:
        lines = iter(source)
        reader = csv.reader(chain([next(lines).lstrip("\ufeff")], lines), strict=True)
        original_header = next(reader)
        header = [csv_format.field_name(name) for name in original_header]
        headings = dict(zip(header, original_header, strict=True))
        allowed |= csv_format.EVIDENCE
        if "id" not in header:
            raise ValueError("Missing Resource ID column")
        if len(header) != len(set(header)) or set(header) - allowed:
            raise ValueError("Use unique supported column names, including ID")
        editable_columns = set(definitions) - {"source_id"} | {"distributions"}
        blank_candidates = [name for name in header if name in editable_columns]
        found = False
        for index, cells in enumerate(reader, 1):
            row = {"row": index, "resource_id": "", "values": {}, "clear_fields": [], "errors": []}
            found = True
            if len(cells) != len(header):
                row["errors"].append("Cell count does not match the header")
                yield row
                continue
            raw = dict(zip(header, cells, strict=True))
            row["legacy_source"] = {
                name: value for name, value in raw.items() if name in csv_format.EVIDENCE and value
            }
            encoding = raw.get("_csv_encoding", "")
            if encoding and encoding not in csv_format.ENCODINGS.values():
                row["errors"].append("Unsupported CSV encoding")
            elif encoding:
                raw = {name: csv_format.decode_cell(value) for name, value in raw.items()}
            if command.mode in {"update", "upsert"}:
                row["blank_fields"] = [name for name in blank_candidates if raw[name] == ""]
            row["resource_id"] = raw.get("id", "")
            if saved_upload:
                row["historical_upload"] = True
            # Historical intake files stored this column as evidence, never as a request to publish.
            if saved_upload and raw.get("publication_state"):
                row["legacy_source"]["Publication State"] = raw["publication_state"]
            elif state := raw.get("publication_state", "").strip().lower():
                if state not in CSV_STATES:
                    row["errors"].append(
                        "Publication State must be draft, published or unpublished."
                    )
                else:
                    row["publication_state"] = state
            if not row["resource_id"].strip() or len(row["resource_id"]) > 512:
                row["errors"].append("Supply a Resource ID of at most 512 characters")
            if raw.get("set_id"):
                requested = raw["set_id"].strip()
                row["requested_set"] = CLEAR_SET if requested.lower() == CLEAR_SET else requested
            if command.set_id and raw.get("set_id") and raw["set_id"] != command.set_id:
                row["errors"].append(
                    "Set ID differs from the selected Set. Select the matching Set or "
                    "choose All accessible Resources to update across Sets."
                )
            for name in [*definitions, "distributions"]:
                value, clear = raw.get(name, ""), raw.get(name + "__clear", "").lower()
                if clear not in {"", "true", "false"}:
                    row["errors"].append(f"{headings[name + '__clear']}: use true or false")
                if name == "source_id" and clear == "true":
                    if value:
                        row["errors"].append("Cannot both clear and set Source")
                    row["source_id"] = None
                    continue
                if clear == "true":
                    if value != "":
                        row["errors"].append(
                            f"{headings[name]}: cannot supply a value and clear it"
                        )
                    if name == "distributions":
                        row["distributions"] = []
                    else:
                        row["clear_fields"].append(name)
                if value == "":
                    continue
                try:
                    if not value.strip():
                        raise ValueError("whitespace-only cells are ambiguous")
                    kind = definitions.get(name, {}).get("kind")
                    if kind in {"list", "integer_list"} or name == "distributions":
                        value = csv_format.list_cell(value, name, headings[name], encoding, kind)
                    elif kind == "boolean":
                        value = value.lower()  # Excel and Google Sheets save TRUE and FALSE.
                        if value not in {"true", "false"}:
                            raise ValueError("use true or false")
                        value = value == "true"
                    if name == "distributions":
                        links = [
                            DistributionEdit.model_validate(item).model_dump() for item in value
                        ]
                        if any(
                            link["distribution_type_id"] not in TYPES.values() for link in links
                        ):
                            raise ValueError("unknown Distribution type")
                        if len(
                            {(link["distribution_type_id"], link["url"]) for link in links}
                        ) != len(links):
                            raise ValueError("duplicate Distribution type/URL")
                        row[name] = links
                    elif name == "source_id":
                        row["source_id"] = wanted_set(value)
                    else:
                        row["values"][name] = value
                except (ValueError, TypeError) as exc:
                    row["errors"].append(f"{headings[name]}: {exc}")
            yield row
        if not found:
            raise ValueError("Supply at least one data row")
    except (csv.Error, ValueError, StopIteration) as exc:
        raise DomainError(422, "invalid_csv", str(exc) or "CSV is empty") from exc


def parse(command, actor, *, saved_upload=False):
    if command.mode in {"add_links", "replace_links"}:
        return distribution_csv.parse(command.csv)
    rows = list(
        parse_rows(io.StringIO(command.csv, newline=""), command, actor, saved_upload=saved_upload)
    )
    ids = Counter(row["resource_id"] for row in rows)
    for row in rows:
        if ids[row["resource_id"]] > 1:
            row["errors"].append("Duplicate Resource ID in this batch")
    return rows


def create_record(row):
    record = {"id": row["resource_id"], **row["values"]}
    if "source_id" in row:
        record["source_id"] = row["source_id"]
    legacy = dict(row.get("legacy_source", {}))
    if "b1g_code_s" in row["values"]:
        legacy["Code"] = row["values"]["b1g_code_s"]
    if legacy:
        record["geomg_v1_source"] = legacy
    if "distributions" in row:
        references = {}
        uris = {value: key for key, value in TYPES.items()}
        for link in row["distributions"]:
            references.setdefault(uris[link["distribution_type_id"]], []).append(
                {
                    key: value
                    for key, value in link.items()
                    if key in {"url", "label"} and value is not None
                }
            )
        record["dct_references_s"] = json.dumps(references)
    return record


def update_command(row):
    return ResourceUpdate(
        lock_version=row["lock_version"],
        values=row["values"],
        clear_fields=row["clear_fields"],
        **({"distributions": row["distributions"]} if "distributions" in row else {}),
    )


def authorize_csv(actor, command):
    resource_import = command.mode in {"create", "upsert"}
    standalone = resource_import and command.set_id is None
    service.authorize_import(actor, unassigned=standalone)
    if not resource_import and not editor.can_update(actor):
        raise DomainError(
            403, "permission_denied", "CSV updates require Resource update permission"
        )
    if not standalone:
        authorize_sets(actor)


def update_restriction(actor, command, record, requested_set):
    """Explain restrictions only for Resources the actor can see."""
    if record["set_id"] and not {"sets:read", "sources:read"}.issubset(actor.permissions):
        return (
            "Ask an administrator for Set and Source read permissions to update assigned Resources."
        )
    if command.set_id and (requested_set or record["set_id"]) != command.set_id:
        reason = "belongs to a different Set" if record["set_id"] else "has no managing Set"
        return f"This Resource {reason}. Choose All accessible Resources and preview again."
    if (
        record["publication_state"] == "published"
        and "resources:edit-published" not in actor.permissions
    ):
        return "Ask an administrator for permission to edit published Resources."
    return None


def validate_publication(actor, state, record, values):
    """Validate the final metadata, including edits made in the same spreadsheet row."""
    if not service.can_change_publication(actor):
        raise ValueError("You need published-edit permission to change publication.")
    if state == "published":
        problems = editor.publication_problems({**record, **values})
        if problems:
            raise ValueError("Before publishing, complete or correct " + ", ".join(problems) + ".")


async def destination_sets(connection, actor, identifiers):
    destinations = {}
    if {"sets:read", "sources:read"}.issubset(actor.permissions):
        for group in chunks(sorted(identifiers)):
            query = select(
                sets.c.set_id, sets.c.title, sets.c.source_id, sets.c.lock_version, sets.c.status
            ).where(sets.c.set_id.in_(group), visible(actor))
            for dest in (await connection.execute(query)).mappings():
                destinations[dest["set_id"]] = dest
    return destinations


async def move_destinations(connection, actor, rows, existing):
    """Resolve only explicit moves of visible records. A selected Set alone is a filter."""
    moves = {
        row["resource_id"]: wanted_set(row["requested_set"])
        for row in rows
        if row.get("requested_set")
        and row["resource_id"] in existing
        and wanted_set(row["requested_set"]) != existing[row["resource_id"]]["set_id"]
        and not row["errors"]
    }
    if not moves:
        return {}
    destinations = {None: STANDALONE}
    actor_id = (
        await membership.existing_actor_id(connection, actor) if None in moves.values() else None
    )
    busy = set()
    allowed = membership.has_permission(actor, "resources:associate")
    if allowed:
        destinations.update(await destination_sets(connection, actor, set(moves.values()) - {None}))
        for group in chunks(list(moves)):
            busy.update(await membership.busy_resources(connection, group))
    resolved = {}
    for row in rows:
        rid = row["resource_id"]
        if rid not in moves:
            continue
        dest = destinations.get(moves[rid])
        if not allowed:
            row["errors"].append(
                "Changing the managing Set requires Resource association permission."
            )
        elif not dest:
            row["errors"].append(
                f"Choose an accessible destination Set that is not deleted, or {CLEAR_SET} "
                "to make the Resource standalone."
            )
        elif rid in busy:
            row["errors"].append(
                "An attachment is pending. Wait for the upload to finish and preview again."
            )
        elif dest is STANDALONE and not membership.keeps_standalone_access(
            actor, actor_id, existing[rid]["created_by_actor_id"]
        ):
            row["errors"].append(membership.STANDALONE_ACCESS)
        else:
            resolved[rid] = dest
    return resolved


async def plan_rows(connection, actor, command, rows):
    """Validate each row against its target and bind the result to the preview."""
    authorize_csv(actor, command)
    scope = await get_set(connection, actor, command.set_id) if command.set_id else None
    occupied = set()
    metadata_import = command.mode in {"upsert", "update"}
    existing = {}
    restrictions = {}
    saved_links = defaultdict(list)
    next_position = {}
    for chunk in chunks(rows):
        identifiers = [row["resource_id"] for row in chunk]
        if command.mode in {"create", "upsert"}:
            occupied.update(
                await connection.scalars(
                    select(resources.c.id).where(resources.c.id.in_(identifiers))
                )
            )
        if command.mode != "create" and editor.can_update(actor):
            query = (
                select(
                    resources,
                    sets.c.title.label("set_title"),
                    sets.c.deleted_at.is_not(None).label("set_deleted"),
                    func.coalesce(sets.c.source_id, resources.c.standalone_source_id).label(
                        "source_id"
                    ),
                    sets.c.lock_version.label("set_version"),
                )
                .outerjoin(sets, sets.c.set_id == resources.c.set_id)
                .where(resources.c.id.in_(identifiers), resource_visible(actor))
            )
            requested = {row["resource_id"]: row.get("requested_set") for row in chunk}
            identifiers = []
            for record in (await connection.execute(query)).mappings():
                # Distribution files cannot move Resources. Keep out-of-scope IDs private.
                if not metadata_import and scope and record["set_id"] != scope.set_id:
                    continue
                if reason := update_restriction(actor, command, record, requested[record["id"]]):
                    restrictions[record["id"]] = reason
                    continue
                existing[record["id"]] = record
                identifiers.append(record["id"])
            if not identifiers:
                continue
            links = (
                (
                    await connection.execute(
                        select(distributions)
                        .where(distributions.c.resource_id.in_(identifiers))
                        .order_by(distributions.c.position, distributions.c.id)
                    )
                )
                .mappings()
                .all()
            )
            for link in links:
                next_position[link["resource_id"]] = link["position"] + 1
                saved_links[link["resource_id"]].append(
                    {name: link[name] for name in ["distribution_type_id", "url", "label"]}
                )
    moves = await move_destinations(connection, actor, rows, existing) if metadata_import else {}
    new_sets = {}
    if command.mode == "upsert" and not scope:
        requested = {
            row["requested_set"]
            for row in rows
            if row.get("requested_set")
            and wanted_set(row["requested_set"])
            and row["resource_id"] not in occupied
        }
        new_sets = await destination_sets(connection, actor, requested)
    requested_sources = {r["source_id"] for r in rows if r.get("source_id")}
    available = set()
    if requested_sources and "sources:read" in actor.permissions:
        for group in chunks(sorted(requested_sources)):
            available.update(
                await connection.scalars(
                    select(source_table.c.source_id).where(
                        source_table.c.source_id.in_(group), source_table.c.deleted_at.is_(None)
                    )
                )
            )
    source_changes = [
        rid
        for row in rows
        if (rid := row["resource_id"]) in existing
        and "source_id" in row
        and existing[rid]["source_id"] != row["source_id"]
    ]
    busy_sources = set()
    for group in chunks(source_changes):
        busy_sources.update(await membership.busy_resources(connection, group))
    for row in rows:
        destination = moves.get(row["resource_id"])
        blank_fields = row.pop("blank_fields", [])
        target = existing.get(row["resource_id"])
        creating = command.mode == "create" or (
            command.mode == "upsert" and row["resource_id"] not in occupied
        )
        for name in csv_format.DATE_COLUMNS:
            if name in row["values"]:
                row["values"][name] = csv_format.spreadsheet_date(
                    name, row["values"][name], target[name] if target is not None else None
                )
        change_source = False
        if (
            creating
            and row["resource_id"] not in occupied
            and not row.pop("historical_upload", False)
            and not re.fullmatch(RESOURCE_ID_PATTERN, row["resource_id"])
        ):
            row["errors"].append(
                "Use letters, digits, hyphens and underscores for new Resource IDs."
            )
        if row.get("publication_state") == "retired" and (
            creating or not target or target["publication_state"] != "retired"
        ):
            row["errors"].append("Publication State must be draft, published or unpublished.")
        if creating and scope:
            row["errors"].extend(source_membership.assertion_errors(row, scope.source_id))
            row["set_id"] = scope.set_id
        elif creating:
            # Historical create-only intake treats Set cells as assertions for later assignment.
            requested = row.get("requested_set")
            if command.mode == "upsert" and requested and wanted_set(requested):
                if dest := new_sets.get(requested):
                    row["errors"].extend(source_membership.assertion_errors(row, dest["source_id"]))
                    row.update(set_id=requested, set_version=dest["lock_version"])
                else:
                    row["errors"].append(
                        "Choose an accessible Set ID or leave it blank for a standalone Resource."
                    )
            elif row.get("source_id") and row["source_id"] not in available:
                row["errors"].append("Choose an accessible Source")
        elif not creating and target is not None:
            # Blank clears populated metadata. Preserve NULL and [] since both export blank.
            for name in blank_fields:
                if name == "distributions":
                    row["distributions"] = []
                elif name not in row["clear_fields"] and target[name] not in (None, []):
                    row["clear_fields"].append(name)
            # Pin the reviewed snapshot in the preview hash for every update mode.
            row["lock_version"] = target["lock_version"]
            if command.mode == "upsert":
                row["matched_version"] = target["lock_version"]
            row["set_id"] = target["set_id"]
            row["set_version"] = target["set_version"]
            if destination is STANDALONE:
                destination = {**destination, "source_id": target["source_id"]}
            if (destination or target)["set_id"]:
                row["errors"].extend(
                    source_membership.assertion_errors(row, (destination or target)["source_id"])
                )
            elif "source_id" in row and row["source_id"] != target["source_id"]:
                if not membership.has_permission(actor, "resources:associate"):
                    row["errors"].append("Changing Source requires association permission")
                elif row["resource_id"] in busy_sources:
                    row["errors"].append(
                        "An attachment is pending. Wait for the upload to finish and preview again."
                    )
                elif row["source_id"] and row["source_id"] not in available:
                    row["errors"].append("Choose an accessible Source")
                elif destination:
                    destination["source_id"] = row["source_id"]
                else:
                    change_source = True
        row.update(
            outcome="invalid",
            changes={},
            warnings=[
                f"{name} is kept in upload history. Current settings are managed separately."
                for name in row.get("legacy_source", {})
            ],
            supplied_fields=[
                *row["values"],
                *(["publication_state"] if "publication_state" in row else []),
                *(["distributions"] if "distributions" in row else []),
            ],
        )
        if row["errors"]:
            continue
        try:
            if creating:
                if row["clear_fields"]:
                    raise ValueError("Clear columns apply only to updates")
                record = create_record(row)
                record.pop("geomg_v1_source", None)
                values, _, errors, warnings = normalize(
                    record, publication_labels=csv_format.LABELS
                )
                if errors:
                    outcome = "invalid"
                elif row["resource_id"] in occupied:
                    outcome = "skipped"
                else:
                    outcome = "create"
                state = row.get("publication_state", "draft")
                if outcome == "create" and state != "draft":
                    validate_publication(actor, state, {}, values)
                if outcome == "skipped":
                    warnings.append("ID already exists; no existing Resource will be changed")
                row.update(outcome=outcome, errors=errors, warnings=row["warnings"] + warnings)
                row["changes"] = {
                    name: {"before": None, "after": value} for name, value in row["values"].items()
                }
                if outcome == "create":
                    row["changes"].update(
                        {
                            k: {"before": None, "after": v}
                            for k, v in values.items()
                            if k not in {"id"}
                        }
                    )
                    row["changes"]["publication_state"] = {"before": None, "after": state}
                if "distributions" in row:
                    row["changes"]["distributions"] = {"before": [], "after": row["distributions"]}
            else:
                if target is None:
                    if row["resource_id"] in restrictions:
                        raise ValueError(restrictions[row["resource_id"]])
                    if command.mode == "update":
                        raise ValueError(
                            "No matching Resource in your selected scope. For a new record, "
                            "use the Resource CSV import page."
                        )
                    if command.mode == "upsert":
                        if not editor.can_update(actor):
                            raise ValueError(
                                "This ID already exists. Ask an administrator for Resource "
                                "update permission."
                            )
                        raise ValueError(
                            "This ID is reserved. Ask an administrator to check whether the "
                            "Resource was deleted or you need access to its Set or intake batch."
                        )
                    raise ValueError("Resource missing or unavailable in your selected scope")
                if command.mode in {"add_links", "replace_links"}:
                    row["next_position"] = next_position.get(row["resource_id"], 0)
                    row["distributions"] = distribution_csv.desired_links(
                        command.mode, row["distributions"], saved_links[row["resource_id"]]
                    )
                current = target["publication_state"]
                state = row.get("publication_state", current)
                if current == "retired" and state not in ("retired", "draft"):
                    raise ValueError("Restore the retired Resource to draft before publishing.")
                # A full CSV export echoes calculated values. Only changed cells override them.
                for name, flag in DERIVED_FLAGS.items():
                    if target[flag] and row["values"].get(name) == target[name]:
                        row["values"].pop(name, None)
                effective = target
                if destination:
                    effective = {**target, "set_id": destination["set_id"]}
                values, links = editor.prepare_changes(
                    effective,
                    update_command(row),
                    saved_links[row["resource_id"]],
                    allowed_states=CSV_STATES if metadata_import else get_args(PublicationState),
                    allow_no_changes=state != current or destination is not None or change_source,
                    warnings=row["warnings"],
                )
                if state != current:
                    validate_publication(actor, state, effective, values)
                    values["publication_state"] = state
                elif state == "published":
                    missing = editor.removed_publication_fields(target, values)
                    if missing:
                        labels = ", ".join(csv_format.LABELS.get(name, name) for name in missing)
                        raise ValueError(
                            f"Keep the required fields for this published Resource: {labels}."
                        )
                    row["warnings"].append("This Resource is published. Changes will be public.")
                changes = {
                    name: {"before": target[name], "after": value} for name, value in values.items()
                }
                if change_source:
                    changes["source_id"] = {
                        "before": target["source_id"],
                        "after": row["source_id"],
                    }
                if destination:
                    row["set_id"] = destination["set_id"]
                    row["destination_version"] = destination["lock_version"]
                    row["previous_source_id"] = target["source_id"]
                    row["destination_source_id"] = destination["source_id"]
                    changes["set_id"] = {
                        "before": target["set_id"],
                        "after": destination["set_id"],
                        "before_title": target["set_title"],
                        "before_deleted": target["set_deleted"],
                        "after_title": destination["title"],
                    }
                    if target["source_id"] != destination["source_id"]:
                        changes["source_id"] = {
                            "before": target["source_id"],
                            "after": destination["source_id"],
                        }
                if links is not None:
                    if "distributions" in blank_fields and not links:
                        row["clear_fields"].append("distributions")
                    changes["distributions"] = {
                        "before": saved_links[row["resource_id"]],
                        "after": links,
                    }
                    if command.mode in {"add_links", "replace_links"}:
                        row["link_changes"] = distribution_csv.summarize(
                            saved_links[row["resource_id"]], links
                        )
                row.update(outcome="update", changes=changes)
        except DomainError as exc:
            row["outcome"] = (
                "unchanged"
                if exc.code == "no_changes"
                else "conflict"
                if exc.status == 409
                else "invalid"
            )
            if exc.code != "no_changes":
                row["errors"].append(exc.message)
        except (ValueError, ValidationError) as exc:
            row["errors"].append(str(exc))
    await warn_unresolved(
        connection,
        actor,
        (
            (r["resource_id"], r["values"], r["warnings"])
            for r in rows
            if r["outcome"] in {"create", "update"}
        ),
    )
    result = {
        "items": rows,
        "ready": sum(row["outcome"] in {"create", "update"} for row in rows),
    }
    result = jsonable_encoder(result)
    result["preview_hash"] = service.digest(
        {
            "request": command.model_dump(mode="json", exclude={"preview_hash", "confirmed"}),
            "set_version": scope.lock_version if scope else None,
            **result,
        }
    )
    return result


async def plan(connection, actor, command):
    return await plan_rows(connection, actor, command, parse(command, actor))


async def preview(engine, actor, command):
    async with engine.begin() as connection:
        return await plan(connection, actor, command)


async def current_owners(connection, actor, rows):
    owners = {}
    for group in chunks(rows):
        query = (
            select(resources.c.id, resources.c.set_id)
            .outerjoin(sets, resources.c.set_id == sets.c.set_id)
            .where(resource_visible(actor), resources.c.id.in_([r["resource_id"] for r in group]))
        )
        owners.update((await connection.execute(query)).tuples().all())
    return owners


async def authorize_report(connection, actor, report, command=None):
    # Intake receipts may include before-values from updates outside the intake queue.
    matched = [row for row in report["items"] if "matched_version" in row]
    if matched and not editor.can_update(actor):
        raise DomainError(403, "permission_denied", "Resource update permission required")
    assigned = [row for row in report["items"] if row["outcome"] == "created" and row.get("set_id")]
    if actor.set_ids is not None and any(row["set_id"] not in actor.set_ids for row in assigned):
        raise DomainError(
            403, "permission_denied", "Import report is no longer available in this scope"
        )
    if assigned or any(row.get("set_id") for row in matched):
        authorize_sets(actor)
    for row in report["items"]:
        move = row["changes"].get("set_id")
        if "source_id" in row["changes"] and not membership.has_permission(
            actor, "resources:associate"
        ):
            raise DomainError(403, "permission_denied", "Source reassignment report unavailable")
        if move and (
            not membership.has_permission(actor, "resources:associate")
            or (
                move["before"] and actor.set_ids is not None and move["before"] not in actor.set_ids
            )
        ):
            raise DomainError(403, "permission_denied", "Set reassignment report unavailable")
    exposed = list(matched) + assigned
    if command is not None:
        for row in report["items"]:
            if "matched_version" in row or (row["outcome"] == "created" and row.get("set_id")):
                continue
            if row["outcome"] == "created" or (
                command.mode not in {"create", "upsert"}
                and (row.get("set_id") or row["outcome"] in {"updated", "unchanged"})
            ):
                exposed.append(row)
    owners = await current_owners(connection, actor, exposed)
    for row in exposed:
        identifier = row["resource_id"]
        intake_create = report.get("batch_id") and row["outcome"] == "created"
        original_owner = row.get("set_id", command.set_id if command else None)
        if identifier not in owners or (not intake_create and owners[identifier] != original_owner):
            raise DomainError(
                403, "permission_denied", "Import report is no longer available in this scope"
            )


async def commit(engine, actor, command, key, software_version):
    authorize_csv(actor, command)
    if not command.confirmed:
        raise DomainError(422, "confirmation_required", "Confirm the CSV preview")
    async with engine.begin() as connection:
        await connection.execute(text("SELECT pg_advisory_xact_lock(718443802)"))
        locked = set()
        actor_id = await actor_identity(connection, actor)
        criteria = (
            commands.c.actor_id == actor_id,
            commands.c.operation == "resource:csv",
            commands.c.idempotency_key == key,
        )
        previous = (await connection.execute(select(commands).where(*criteria))).mappings().first()
        request_hash = service.digest(command.model_dump(mode="json"))
        if previous and previous["request_hash"] != request_hash:
            raise DomainError(
                409, "idempotency_conflict", "CSV key already used for different input"
            )
        # A committed upload already has validated rows, including historical file layouts.
        parsed = previous["response"]["items"] if previous else parse(command, actor)
        # Lock both ends of a move in the same order as individual reassignment.
        owners = {}
        if command.set_id:
            locked.add(command.set_id)
        if command.mode != "create":
            owners = await current_owners(connection, actor, parsed)
            locked.update(owner for owner in owners.values() if owner is not None)
            if not command.set_id and command.mode == "upsert":
                locked.update(
                    row["requested_set"]
                    for row in parsed
                    if row.get("requested_set")
                    and wanted_set(row["requested_set"])
                    and row["resource_id"] not in owners
                )
            if membership.has_permission(actor, "resources:associate"):
                locked.update(
                    wanted_set(row["requested_set"])
                    for row in parsed
                    if row.get("requested_set")
                    and wanted_set(row["requested_set"])
                    and row["resource_id"] in owners
                )
        for group in chunks(sorted(locked)):
            await connection.execute(
                select(sets.c.set_id)
                .where(sets.c.set_id.in_(group), set_scope(actor))
                .order_by(sets.c.set_id)
                .with_for_update()
            )
        if command.set_id:
            await get_set(connection, actor, command.set_id)
        if owners:
            unassigned = sorted(identifier for identifier, owner in owners.items() if owner is None)
            for group in chunks(unassigned):
                await connection.execute(
                    select(resources.c.id)
                    .where(resources.c.id.in_(group))
                    .order_by(resources.c.id)
                    .with_for_update()
                )
        if previous:
            report = previous["response"]
            await authorize_report(connection, actor, report, command)
            return report
        # Lock the Set first, matching individual edit/import lock ordering.
        # The Set lock prevents concurrent Resource edits while validating/applying.
        result = await plan_rows(connection, actor, command, parsed)
        if result["preview_hash"] != command.preview_hash or any(
            r.get("set_id") and r["set_id"] not in locked for r in result["items"]
        ):
            raise DomainError(409, "stale_preview", "Data changed; preview the CSV again")
        if not command.set_id and (
            command.mode == "create" or any(r["outcome"] == "create" for r in result["items"])
        ):
            from app.resources.intake import save_batch

            await save_batch(connection, actor, actor_id, command, result, key, software_version)
        else:
            await apply_rows(connection, actor, actor_id, command, result, key, software_version)
        await connection.execute(
            insert(commands).values(
                actor_id=actor_id,
                operation="resource:csv",
                idempotency_key=key,
                request_hash=request_hash,
                response=result,
            )
        )
        return result


def columns(actor, format: csv_format.Format = "labels"):
    return [
        name if format == "technical" else LABELS[name]
        for name in PROFILE
        if name in EDITABLE or name in {"id", "set_id", "source_id", "b1g_publication_state_s"}
    ] + ["_csv_encoding" if format == "technical" else "CSV Encoding"]


async def export(
    connection,
    actor,
    q="",
    set_id=None,
    ids=None,
    filters=None,
    format: csv_format.Format | Literal["distributions"] = "labels",
    *,
    selection_id=None,
):
    from app.resources import copy_export, search, selections
    from app.resources.selection_models import selection_items

    await search.check_fields(connection, filters)
    if format == "distributions":
        statement = distribution_csv.query(actor, q, set_id, filters, ids)
        stream = distribution_csv.stream
    else:
        statement = copy_export.query(
            actor, columns(actor, format), q, set_id, filters, ids, format=format
        )
        stream = copy_export.stream
    if selection_id is not None:
        if q or set_id or ids is not None or filters:
            raise DomainError(
                422, "ambiguous_selection", "Use a saved selection or search criteria, not both"
            )
        await selections.readable(connection, actor, selection_id)
        members = select(selection_items.c.resource_id).where(
            selection_items.c.selection_id == selection_id
        )
        statement = statement.where(resources.c.id.in_(members))
    return stream(connection, statement)


async def apply_rows(
    connection,
    actor,
    actor_id,
    command,
    result,
    key,
    software_version,
    *,
    intake_batch_id=None,
    enqueue=True,
):
    """Execute database batches without a query/receipt per Resource."""
    ready = [row for row in result["items"] if row["outcome"] in {"create", "update"}]
    created = sum(row["outcome"] == "create" for row in ready)
    if created:
        await connection.execute(
            insert(imports).values(
                id=key,
                intake_batch_id=intake_batch_id,
                actor_id=actor_id,
                set_id=command.set_id,
                request_hash=service.digest(command.model_dump(mode="json")),
                response={"created": created, "csv": True},
            )
        )
    for chunk in chunks(ready):
        records, sources, links, events = [], [], [], []
        associations, assigned = [], []
        updates = defaultdict(list)
        replace_links = []
        replacements = {}
        for row in chunk:
            start_position = 0
            identifier = row["resource_id"]
            if row["outcome"] == "create":
                record = create_record(row)
                values, normalized_links, _, _ = normalize(record)
                state = row["changes"]["publication_state"]["after"]
                records.append(
                    {
                        **values,
                        **derivation_flags(values, record),
                        "set_id": row.get("set_id"),
                        **(
                            {"standalone_source_id": row["source_id"]}
                            if not row.get("set_id") and row.get("source_id")
                            else {}
                        ),
                        "created_by_actor_id": actor_id,
                        "publication_state": state,
                        "b1g_publication_state_s": state,
                        "import_id": str(key),
                    }
                )
                if "gbl_mdVersion_s" not in row["supplied_fields"]:
                    record.pop("gbl_mdVersion_s", None)
                if "publication_state" in row:
                    record["publication_state"] = state
                sources.append(
                    {
                        "resource_id": identifier,
                        "import_id": key,
                        "source_record": record,
                        "warnings": row["warnings"],
                    }
                )
                desired_links = row.get("distributions", normalized_links)
                row["outcome"] = "created"
                details = {
                    "import_id": str(key),
                    "created": 1,
                    "skipped": 0,
                    "invalid": 0,
                    "resource_ids": [identifier],
                    "publication_state": state,
                }
                action = "resources.imported"
            else:
                values = {
                    name: stored_value(name, change["after"])
                    for name, change in row["changes"].items()
                    if name not in {"distributions", "source_id"}
                }
                values.update(derivation_flags(values, row["values"]))
                if "set_id" in values:
                    values["standalone_source_id"] = (
                        None if values["set_id"] else row["destination_source_id"]
                    )
                elif "source_id" in row["changes"]:
                    values["standalone_source_id"] = row["source_id"]
                if "publication_state" in values:
                    values["b1g_publication_state_s"] = values["publication_state"]
                names = tuple(sorted(values))
                updates[names].append(
                    {"target_id": identifier, **{"value_" + name: values[name] for name in names}}
                )
                desired_links = row["changes"].get("distributions", {}).get("after")
                if desired_links is not None:
                    if command.mode == "add_links":
                        start_position = row["next_position"]
                        existing_count = len(row["changes"]["distributions"]["before"])
                        desired_links = desired_links[existing_count:]
                    elif command.mode == "replace_links":
                        replacements[identifier] = desired_links
                        desired_links = None
                    else:
                        replace_links.append(identifier)
                row["outcome"] = "updated"
                action = "resource.updated"
                details = {
                    "resource_id": identifier,
                    "fields": sorted(row["changes"]),
                    "clear_fields": row["clear_fields"],
                    "lock_version": row["lock_version"] + 1,
                }
                if move := row["changes"].get("set_id"):
                    associations.extend(
                        membership.association_events(
                            actor,
                            actor_id,
                            {
                                "resource_id": identifier,
                                "set_id": move["after"],
                                "source_id": row["destination_source_id"],
                                "lock_version": details["lock_version"],
                            },
                            move["before"],
                            row["previous_source_id"],
                            f"Set ID changed in Resource CSV row {row['row']}",
                            uuid5(key, str(row["row"])),
                            key,
                            software_version,
                        )
                    )
                    if move["before"] is None and move["after"] is not None:
                        assigned.append(identifier)
                if transition := row["changes"].get("publication_state"):
                    details.update({"from": transition["before"], "to": transition["after"]})
            if desired_links:
                links.extend(
                    {
                        "resource_id": identifier,
                        "distribution_type_id": link["distribution_type_id"],
                        "url": link["url"],
                        "label": link.get("label"),
                        "position": position + start_position,
                        "import_id": str(key),
                    }
                    for position, link in enumerate(desired_links)
                )
            events.append(
                {
                    "id": uuid4(),
                    "set_id": row.get("set_id"),
                    "resource_id": identifier if row.get("set_id") is None else None,
                    "actor_id": actor_id,
                    "actor_display_name": actor.display_name,
                    "action": action,
                    "software_version": software_version,
                    "correlation_id": key,
                    "idempotency_key": uuid5(key, str(row["row"])),
                    "details": details,
                }
            )
        # SQLAlchemy executemany requires equal key sets; group sparse create rows.
        grouped = defaultdict(list)
        for record in records:
            grouped[tuple(sorted(record))].append(record)
        for group in grouped.values():
            await connection.execute(insert(resources), group)
        if enqueue:
            await queue_projections(connection, [record["id"] for record in records])
        if sources:
            await connection.execute(insert(evidence), sources)
        for names, group in updates.items():
            await connection.execute(
                update(resources)
                .where(resources.c.id == bindparam("target_id"))
                .values(
                    **{name: bindparam("value_" + name) for name in names},
                    lock_version=resources.c.lock_version + 1,
                    updated_at=func.clock_timestamp(),
                    gbl_mdModified_dt=func.timezone("UTC", func.clock_timestamp()),
                ),
                group,
            )
            if enqueue:
                await queue_projections(connection, [item["target_id"] for item in group])
        if assigned:
            await membership.complete_intake_assignments(connection, assigned)
        if associations:
            await connection.execute(insert(activity), associations)
        if replace_links:
            await connection.execute(
                delete(distributions).where(distributions.c.resource_id.in_(replace_links))
            )
        if replacements:
            await distribution_csv.replace_groups(connection, replacements, key)
        for group in chunks(links):
            await connection.execute(insert(distributions), group)
        if events:
            await connection.execute(insert(activity), events)
