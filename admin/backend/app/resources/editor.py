"""Shared compact editor contract and selective draft mutations."""

import asyncio
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import ARRAY, Boolean, Integer, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources.association_models import resource_licensed_accesses as access
from app.resources.create import can_create
from app.resources.distributions import save_links
from app.resources.models import distributions, projection_requests, resources
from app.resources.profile import (
    CHOICES,
    EDITABLE,
    LABELS,
    MEDIATORS,
    PROFILE,
    SECTIONS,
    derivation_flags,
)
from app.resources.relationships import warn_unresolved
from app.resources.schemas import PublicationChange, ResourceDetailResponse
from app.resources.search import resource_visible
from app.resources.service import (
    can_change_publication,
    detail,
    digest,
    publication_options,
    verified_projection,
)
from app.resources.validation import (
    PUBLICATION_REQUIRED,
    TYPES,
    VOCABULARY,
    normalize,
)
from app.sets.models import commands, sets
from app.sets.service import set_scope

GROUPS = {
    section: [name for name, f in PROFILE.items() if f["section"] == section and name in EDITABLE]
    for section in SECTIONS
}


def can_update(actor):
    return actor.kind == "user" and {"resources:read", "resources:update"}.issubset(
        actor.permissions
    )


def can_bulk_edit(actor):
    return can_update(actor) and "resources:bulk-update" in actor.permissions


def contract(actor):
    fields = []
    for section, names in GROUPS.items():
        for name in names:
            column = resources.c[name]
            kind = (
                "integer_list"
                if isinstance(column.type, ARRAY) and isinstance(column.type.item_type, Integer)
                else "list"
                if isinstance(column.type, ARRAY)
                else "boolean"
                if isinstance(column.type, Boolean)
                else "text"
            )
            fields.append(
                {
                    "name": name,
                    "label": LABELS[name],
                    "section": section,
                    "kind": kind,
                    "required": False,
                    "control": PROFILE[name]["control"],
                    "choices": CHOICES.get(name, []),
                    "multiline": PROFILE[name]["control"] == "Multiline text",
                }
            )
    return {
        "fields": fields,
        "sections": SECTIONS,
        "distribution_types": VOCABULARY,
        "can_update": can_update(actor),
        "can_create": can_create(actor),
        "can_choose_set": {"sets:read", "sources:read"}.issubset(actor.permissions),
        "can_bulk_edit": can_bulk_edit(actor),
        "maximum_values": 1000,
    }


async def suggested_contract(engine, actor):
    from app.resources.profile import LANGUAGE_ROWS

    result = contract(actor)
    async with engine.connect() as connection:
        suggestions = {}
        for field in result["fields"]:
            if field["control"] != "Autocomplete (free entry)":
                continue
            name = field["name"]
            if name == "b1g_dct_mediator_sm":
                field["suggestions"] = MEDIATORS
                continue
            if name == "dct_language_sm":
                field["suggestions"] = [
                    value
                    for code, alt, label in LANGUAGE_ROWS
                    for value in (code, alt, label.split("; ")[0])
                    if value
                ]
                continue
            key = name if name.startswith("b1g_") or name == "schema_provider_s" else "id"
            if key not in suggestions:
                col = resources.c[key]
                value = func.unnest(col) if isinstance(col.type, ARRAY) else col
                sample = (
                    select(value.label("suggestion"))
                    .outerjoin(sets, sets.c.set_id == resources.c.set_id)
                    .where(resource_visible(actor), col.is_not(None))
                    .limit(1000)
                    .subquery()
                )
                suggestions[key] = sorted(
                    {v for v in await connection.scalars(select(sample)) if v}
                )[:200]
            field["suggestions"] = suggestions[key]
    return result


def validate_fields(command):
    unknown = (set(command.values) | set(command.clear_fields)) - EDITABLE
    if unknown:
        raise DomainError(
            422, "invalid_fields", "Fields are not editable: " + ", ".join(sorted(unknown))
        )
    if set(command.values) & set(command.clear_fields):
        raise DomainError(422, "ambiguous_clear", "Do not supply and clear the same field")


def normalize_erased_inputs(command):
    # Erasing a text or date input has the same validation, derivation and
    # audit semantics as Clear. Keep omitted fields and typed values intact.
    erased = [
        name
        for name, value in command.values.items()
        if value == "" and PROFILE[name]["data_type"] in {"String", "Date", "Datetime"}
    ]
    if not erased:
        return command
    return command.model_copy(
        update={
            "values": {k: v for k, v in command.values.items() if k not in erased},
            "clear_fields": [*command.clear_fields, *erased],
        }
    )


def removed_publication_fields(row, values):
    """Legacy published records may be incomplete, but edits cannot drop required values."""
    return sorted(
        name for name in PUBLICATION_REQUIRED if name in values and row[name] and not values[name]
    )


def publication_problems(row):
    problems = []
    for name in sorted(PUBLICATION_REQUIRED):
        value = row.get(name)
        entries = value if isinstance(value, list) else [value]
        if not entries or any(not entry or not entry.strip() for entry in entries):
            problems.append(LABELS.get(name, name))
    return problems


def prepare_publication(actor, row, command):
    if row["lock_version"] != command.lock_version:
        raise DomainError(409, "stale_version", "This Resource changed. Review the latest version.")
    if command.restore_retired:
        if row["publication_state"] != "retired":
            raise DomainError(409, "not_retired", "Only a retired Resource can be restored.")
        return {"publication_state": "draft", "b1g_publication_state_s": "draft"}
    targets, blocker = publication_options(actor, row)
    if command.target not in targets:
        raise DomainError(
            409, "read_only", blocker or "This publication transition is unavailable."
        )
    if command.target == "published":
        problems = publication_problems(row)
        if problems:
            raise DomainError(
                422,
                "publication_incomplete",
                "Before publishing, complete or correct: " + ", ".join(problems),
            )
    return {"publication_state": command.target, "b1g_publication_state_s": command.target}


async def edit(
    engine,
    actor,
    identifier,
    command,
    key,
    software_version,
    *,
    dry_run=False,
    published=False,
    preview_id=None,
):
    if not can_update(actor):
        raise DomainError(
            403, "permission_denied", "Resource editing requires staff update permission"
        )
    publication = isinstance(command, PublicationChange)
    if publication:
        if not can_change_publication(actor):
            raise DomainError(
                403, "permission_denied", "Published Resource editing permission required"
            )
        operation = f"resource:publication:{identifier}"
    else:
        validate_fields(command)
        operation = f"{'published-edit' if published else 'resource:update'}:{identifier}"
    payload = command.model_dump(mode="json", exclude_unset=True)
    request_hash = digest(payload)
    async with engine.begin() as connection:
        # All writers take the managing Set before the Resource, matching imports,
        # reassignment and retirement. A joined FOR UPDATE has no such lock order.
        ownership = (
            await connection.execute(
                select(resources.c.set_id)
                .outerjoin(sets, resources.c.set_id == sets.c.set_id)
                .where(resources.c.id == identifier, resource_visible(actor))
            )
        ).first()
        if ownership is None:
            raise DomainError(404, "not_found", "Resource not found")
        set_id = ownership.set_id
        if set_id is not None:
            await connection.execute(
                select(sets.c.set_id)
                .where(sets.c.set_id == set_id, set_scope(actor))
                .with_for_update()
            )
        row = (
            (
                await connection.execute(
                    select(resources)
                    .outerjoin(sets, resources.c.set_id == sets.c.set_id)
                    .where(
                        resources.c.id == identifier,
                        resources.c.set_id == set_id,
                        resource_visible(actor),
                    )
                    .with_for_update(of=resources)
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(409, "stale_version", "Resource association changed. Reload it")
        if published:
            if "resources:edit-published" not in actor.permissions:
                raise DomainError(
                    403, "permission_denied", "Published Resource editing permission required"
                )
            if row["publication_state"] != "published":
                raise DomainError(
                    409,
                    "read_only",
                    "Choose a published Resource",
                )
            actor_id = await actor_identity(connection, actor)
            preview_operation = f"published-preview:{identifier}"
            preview_hash = digest([set_id, payload])
            if not dry_run:
                proof = await connection.scalar(
                    select(commands.c.request_hash).where(
                        commands.c.actor_id == actor_id,
                        commands.c.operation == preview_operation,
                        commands.c.idempotency_key == preview_id,
                    )
                )
                if proof != preview_hash:
                    raise DomainError(
                        409, "invalid_preview", "Preview these changes before confirming"
                    )
        if not dry_run:
            if not published:
                actor_id = await actor_identity(connection, actor)
            criteria = (
                commands.c.actor_id == actor_id,
                commands.c.operation == operation,
                commands.c.idempotency_key == key,
            )
            receipt = (
                (await connection.execute(select(commands).where(*criteria))).mappings().first()
            )
            if receipt:
                if receipt["request_hash"] != request_hash:
                    raise DomainError(
                        409,
                        "idempotency_conflict",
                        "This request key was used for different changes",
                    )
                return ResourceDetailResponse.model_validate(receipt["response"])
            prior_activity = await connection.scalar(
                select(activity.c.id).where(
                    activity.c.actor_id == actor_id,
                    activity.c.set_id == row["set_id"],
                    activity.c.action == "resource.updated",
                    activity.c.idempotency_key == key,
                )
            )
            if prior_activity is not None:
                raise DomainError(
                    409, "idempotency_conflict", "This request key was used for another Resource"
                )
        warnings = []
        if publication:
            values = prepare_publication(actor, row, command)
            links = None
        else:
            command = normalize_erased_inputs(command)
            old = (
                (
                    await connection.execute(
                        select(
                            distributions.c.distribution_type_id,
                            distributions.c.url,
                            distributions.c.label,
                        )
                        .where(distributions.c.resource_id == identifier)
                        .order_by(distributions.c.position, distributions.c.id)
                    )
                )
                .mappings()
                .all()
            )
            values, links = prepare_changes(
                row,
                command,
                old,
                allowed_states=("published",) if published else ("draft", "unpublished"),
                allow_no_changes=command.access_links is not None,
                warnings=warnings,
            )
            if command.access_links is not None:
                saved_access = (
                    (
                        await connection.execute(
                            select(access)
                            .where(access.c.resource_id == identifier)
                            .order_by(access.c.id)
                        )
                    )
                    .mappings()
                    .all()
                )
                if saved_access:
                    row = {
                        **row,
                        "b1g_access_s": {
                            a["institution_code"]: a["access_url"] for a in saved_access
                        },
                    }
                supplied = {a.institution_code: a.access_url for a in command.access_links}
                if supplied != (row["b1g_access_s"] or {}):
                    values["b1g_access_s"] = supplied
                elif not values and links is None:
                    raise DomainError(422, "no_changes", "No changed values to save")
        if published:
            missing = removed_publication_fields(row, values)
            if missing:
                raise DomainError(
                    422,
                    "publication_incomplete",
                    "Keep the required fields for this published Resource: "
                    + ", ".join(LABELS[name] for name in missing),
                )
        if dry_run:
            changes = {
                name: {"before": row[name], "after": value} for name, value in values.items()
            }
            if links is not None:
                changes["distributions"] = {"before": [dict(item) for item in old], "after": links}
            if published:
                preview_id = uuid4()
                await connection.execute(
                    insert(commands).values(
                        actor_id=actor_id,
                        operation=preview_operation,
                        idempotency_key=preview_id,
                        request_hash=preview_hash,
                        response={},
                    )
                )
                return {"preview_id": preview_id, "changes": jsonable_encoder(changes)}
            return jsonable_encoder(changes)
        await connection.execute(
            update(resources)
            .where(resources.c.id == identifier)
            .values(
                **values,
                **derivation_flags(values, () if publication else command.values),
                lock_version=row["lock_version"] + 1,
                updated_at=func.clock_timestamp(),
                gbl_mdModified_dt=func.timezone("UTC", func.clock_timestamp()),
            )
        )
        if "b1g_access_s" in values:
            # Keep IDs and migration provenance for retained institutions.
            remaining = dict(values["b1g_access_s"])
            for existing in saved_access:
                url = remaining.pop(existing["institution_code"], None)
                match = access.c.id == existing["id"]
                if url is None:
                    await connection.execute(delete(access).where(match))
                elif url != existing["access_url"]:
                    await connection.execute(
                        update(access).where(match).values(access_url=url, updated_at=func.now())
                    )
            if remaining:
                await connection.execute(
                    insert(access),
                    [
                        {"resource_id": identifier, "institution_code": code, "access_url": url}
                        for code, url in remaining.items()
                    ],
                )
        if links is not None:
            await save_links(
                connection, identifier, [{**link, "position": i} for i, link in enumerate(links)]
            )
        await connection.execute(
            insert(activity).values(
                id=uuid4(),
                set_id=row["set_id"],
                resource_id=identifier if row["set_id"] is None else None,
                actor_id=actor_id,
                actor_display_name=actor.display_name,
                action="resource.updated",
                software_version=software_version,
                correlation_id=key,
                idempotency_key=key,
                details={
                    "resource_id": identifier,
                    "fields": [*sorted(values), *(["distributions"] if links is not None else [])],
                    **(
                        {"from": row["publication_state"], "to": command.target}
                        if publication
                        else {"clear_fields": sorted(command.clear_fields)}
                    ),
                    "lock_version": row["lock_version"] + 1,
                },
            )
        )
        await connection.execute(
            insert(projection_requests).values(
                resource_id=identifier, resource_version=row["lock_version"] + 1
            )
        )
        # Read on the same transaction so success evidence and the saved view agree.
        result = jsonable_encoder(await detail(engine, actor, identifier, connection=connection))
        await warn_unresolved(connection, actor, [(identifier, values, warnings)])
        result["quality_warnings"] = warnings
        await connection.execute(
            pg_insert(commands).values(
                actor_id=actor_id,
                operation=operation,
                idempotency_key=key,
                request_hash=request_hash,
                response=result,
            )
        )
    return result


async def wait_for_public_read(engine, saved, *, timeout=12):
    """Wait after commit for the projector to verify this exact public revision."""
    result = ResourceDetailResponse.model_validate(saved)
    if result.projection_status != "pending":
        return result
    query = (
        select(projection_requests.c.visible_at)
        .join(resources, resources.c.id == projection_requests.c.resource_id)
        .where(
            resources.c.id == result.id,
            resources.c.lock_version == result.lock_version,
            projection_requests.c.resource_version == result.lock_version,
        )
    )
    try:
        async with asyncio.timeout(timeout):
            while True:
                async with engine.connect() as conn:
                    row = (await conn.execute(query)).first()
                if row is None:
                    return result
                if row.visible_at is not None:
                    return result.model_copy(
                        update={"projection_status": verified_projection(result.publication_state)}
                    )
                await asyncio.sleep(0.2)
    except TimeoutError, SQLAlchemyError:
        # The metadata and outbox already committed. The UI can resume polling.
        return result


def prepare_changes(
    row, command, old, *, allowed_states=("draft",), allow_no_changes=False, warnings=None
):
    """Validate selective changes against a locked row or preview snapshot."""
    if row["publication_state"] not in allowed_states:
        raise DomainError(409, "read_only", "This Resource is read-only for this operation")
    if command.lock_version is not None and row["lock_version"] != command.lock_version:
        raise DomainError(
            409,
            "stale_version",
            "This Resource changed. Load the latest version and review your draft before retrying.",
        )
    values, _, errors, issues = normalize(
        {"id": row["id"], **command.values}, old=row, clears=command.clear_fields
    )
    values.pop("id", None)
    if warnings is not None:
        warnings.extend(issues)
    for name, value in command.values.items():
        if isinstance(value, str) and value and not value.strip():
            errors.append(f"{LABELS[name]}: whitespace-only text is not an explicit clear")
        if (
            value != row[name]
            and isinstance(value, list)
            and any(isinstance(item, str) and not item.strip() for item in value)
        ):
            errors.append(f"{LABELS[name]}: remove blank entries; use an empty list for no values")
    if errors:
        raise DomainError(422, "validation_error", "; ".join(errors))
    values = {name: value for name, value in values.items() if row[name] != value}
    links = None
    if command.distributions is not None:
        links = [link.model_dump() for link in command.distributions]
        keys = [(link["distribution_type_id"], link["url"]) for link in links]
        if len(set(keys)) != len(keys) or any(
            link["distribution_type_id"] not in TYPES.values() for link in links
        ):
            raise DomainError(
                422,
                "invalid_distributions",
                "Choose known Distribution types and unique type/URL pairs",
            )
        if [dict(item) for item in old] == links:
            links = None
    if not values and links is None and not allow_no_changes:
        raise DomainError(422, "no_changes", "No changed values to save")
    return values, links
