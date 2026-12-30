"""Set commands commit identity, typed Activity and receipts together."""

import hashlib
import json
from contextlib import nullcontext
from uuid import UUID, uuid4

from sqlalchemy import func, insert, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from app.activity import activity
from app.auth import Actor
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources.models import resources
from app.sets.models import commands, set_activities, sets
from app.sets.schemas import (
    LegacySetCreate,
    LegacySetUpdate,
    PreRenameSetCreate,
    PreRenameSetUpdate,
    SetBrowse,
    SetCreate,
    SetResponse,
    SetUpdate,
)
from app.sources.models import sources
from app.sources.service import get_source
from app.workflows.catalog import catalog, require_catalog

READ = "sets:read"
HISTORY = "set-activity:read"
SOURCE_READ = "sources:read"
SOURCE_USE = "sources:use"
CREATE = "sets:create"
UPDATE = "sets:update"


class SetError(DomainError):
    """Use the shared structured domain-error response."""


def authorize(actor: Actor, *permissions: str):
    # Explicit Set and Source grants; Lifecycle membership is not Set authority.
    if actor.kind != "user" or not {READ, SOURCE_READ, *permissions}.issubset(actor.permissions):
        raise SetError(403, "permission_denied", "Human staff Set permission required")


def serialize(row):
    return SetResponse.model_validate(
        {key: value for key, value in row.items() if key in SetResponse.model_fields}
    )


def visible(actor: Actor):
    return sets.c.deleted_at.is_(None) & set_scope(actor)


def set_scope(actor: Actor):
    return sets.c.set_id.in_(actor.set_ids) if actor.set_ids is not None else true()


def set_query():
    count = (
        select(func.count())
        .select_from(resources)
        .where(resources.c.set_id == sets.c.set_id, resources.c.deleted_at.is_(None))
        .correlate(sets)
        .scalar_subquery()
    )
    latest = func.max(set_activities.c.date)
    dates = (
        select(
            latest.label("last_activity"),
            latest.filter(set_activities.c.activity_type == "review").label("last_reviewed"),
            latest.filter(set_activities.c.activity_type == "harvest").label("last_harvested"),
        )
        .where(set_activities.c.set_id == sets.c.set_id)
        .correlate(sets)
        .lateral()
    )
    return (
        select(
            sets,
            dates,
            sources.c.title.label("source_title"),
            count.label("resource_count"),
            sources.c.deleted_at.is_not(None).label("source_deleted"),
            func.to_jsonb(catalog.table_valued()).op("-")("edit_token").label("workflow_entry"),
        )
        .select_from(sets.join(sources, sets.c.source_id == sources.c.source_id))
        .join(dates, true())
        .outerjoin(catalog, catalog.c.workflow_id == sets.c.workflow_catalog_id)
    )


async def get_set(connection, actor, set_id, *, lock=False):
    authorize(actor)
    query = set_query().where(sets.c.set_id == set_id, visible(actor))
    if lock:
        query = query.with_for_update(of=sets)
    row = (await connection.execute(query)).mappings().first()
    if row is None:
        raise SetError(404, "not_found", "Set not found or inaccessible")
    return serialize(row)


async def list_sets(engine, actor, filters: SetBrowse):
    authorize(actor)
    if filters.status == "retired":
        authorize(actor, "sets:retired-read")
    query = set_query().where(visible(actor))
    if filters.q:
        query = query.where(
            or_(
                *(
                    column.icontains(filters.q, autoescape=True)
                    for column in (sets.c.title, sets.c.set_id, sets.c.code, sets.c.legacy_code)
                )
            )
        )
    if filters.status and filters.status != "all":
        query = query.where(sets.c.status == filters.status)
    elif filters.status is None or "sets:retired-read" not in actor.permissions:
        query = query.where(sets.c.status != "retired")
    if filters.source_id:
        query = query.where(sets.c.source_id == filters.source_id)
    if filters.tag:
        query = query.where(sets.c.tags.contains([filters.tag]))
    columns = query.selected_columns
    for name in ("last_activity", "last_reviewed", "last_harvested"):
        if start := getattr(filters, name + "_from"):
            query = query.where(columns[name] >= start)
        if end := getattr(filters, name + "_to"):
            query = query.where(columns[name] <= end)
    sort = columns[filters.sort]
    if filters.sort in ("title", "code"):
        sort = func.lower(sort)
    order = sort.desc() if filters.direction == "desc" else sort.asc()
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="REPEATABLE READ")
        async with connection.begin():
            total = await connection.scalar(
                select(func.count()).select_from(query.with_only_columns(sets.c.set_id).subquery())
            )
            rows = (
                (
                    await connection.execute(
                        query.order_by(order.nulls_last(), sets.c.set_id)
                        .offset(filters.offset)
                        .limit(filters.limit)
                    )
                )
                .mappings()
                .all()
            )
    return {
        "items": [serialize(row) for row in rows],
        "total": total,
        "offset": filters.offset,
        "limit": filters.limit,
    }


async def replay_set(connection, snapshot):
    """Adapt an old receipt without substituting later Set edits or activity."""
    if "admin_notes" in snapshot:
        snapshot = dict(snapshot)
        snapshot["set_notes"] = snapshot.pop("admin_notes")
    if "source_title" in snapshot:
        return SetResponse.model_validate(snapshot)
    title = await connection.scalar(
        select(sources.c.title).where(sources.c.source_id == snapshot["source_id"])
    )
    return serialize(
        {
            **snapshot,
            "source_title": title,
            "code": "",
            "tags": snapshot["tags"].split("|"),
            "last_activity": None,
            "last_reviewed": None,
            "last_harvested": None,
        }
    )


async def command_receipt(connection, actor_id, operation, key, payload, response_model):
    """Claim a Set command or replay it after the caller rechecks current access."""
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    criteria = (
        commands.c.actor_id == actor_id,
        commands.c.operation == operation,
        commands.c.idempotency_key == key,
    )
    inserted = await connection.scalar(
        pg_insert(commands)
        .values(actor_id=actor_id, operation=operation, idempotency_key=key, request_hash=digest)
        .on_conflict_do_nothing()
        .returning(commands.c.idempotency_key)
    )
    if inserted is None:
        receipt = (await connection.execute(select(commands).where(*criteria))).mappings().one()
        if receipt["request_hash"] != digest:
            raise SetError(
                409, "idempotency_conflict", "Request key already used for different changes"
            )
        if response_model is SetResponse:
            return criteria, await replay_set(connection, receipt["response"])
        return criteria, response_model.model_validate(receipt["response"])
    return criteria, None


async def write_activity(
    connection,
    actor,
    actor_id,
    set_id,
    key,
    software_version,
    *,
    action,
    details,
    outcome="succeeded",
    occurred_at=None,
    reason=None,
    origin="geomg-admin",
):
    """Append typed evidence inside the caller's transaction; never commit independently."""
    values = dict(
        id=uuid4(),
        set_id=set_id,
        actor_id=actor_id,
        actor_display_name=actor.display_name,
        action=action,
        outcome=outcome,
        software_version=software_version,
        correlation_id=uuid4(),
        idempotency_key=key,
        details=details,
        recorded_at=func.clock_timestamp(),
        reason=reason,
        origin=origin,
    )
    if occurred_at is not None:
        values["occurred_at"] = occurred_at
    return (
        (await connection.execute(insert(activity).values(**values).returning(activity)))
        .mappings()
        .one()
    )


async def mutate(
    engine,
    actor,
    command: SetCreate | SetUpdate | LegacySetCreate | LegacySetUpdate,
    key: UUID,
    software_version: str,
    set_id: str | None = None,
    *,
    connection=None,
):
    authorize(actor, *((CREATE, SOURCE_USE) if set_id is None else (UPDATE,)))
    if set_id is None and actor.set_ids is not None:
        raise SetError(403, "permission_denied", "Creating a Set requires unrestricted Set scope")
    # Excluding the generated ID makes retries of an omitted-ID create replayable.
    # Hash historical requests with their original field names.
    payload = command.model_dump(mode="json", exclude_unset=True, by_alias=True)
    if "source_id" in payload:
        authorize(actor, SOURCE_USE)
    operation = "create" if set_id is None else f"update:{set_id}"
    # CSV batches supply their outer transaction so all rows and evidence commit together.
    async with engine.begin() if connection is None else nullcontext(connection) as connection:
        if set_id is not None and "source_id" in payload:
            await get_source(connection, actor, command.source_id, lock=True)
        previous = None if set_id is None else await get_set(connection, actor, set_id, lock=True)
        if previous is None:
            await get_source(connection, actor, command.source_id, lock=True)
        actor_id = await actor_identity(connection, actor)
        criteria, replay = await command_receipt(
            connection, actor_id, operation, key, payload, SetResponse
        )
        if replay is not None:
            return replay
        if isinstance(
            command, (LegacySetCreate, LegacySetUpdate, PreRenameSetCreate, PreRenameSetUpdate)
        ):
            raise SetError(422, "validation_error", "Use the current editable Set fields")
        if "workflow_catalog_id" in payload:
            await require_catalog(connection, payload["workflow_catalog_id"])
        if previous is None:
            changed_fields = set(payload) - {"set_id"}
            set_id = command.set_id
            try:
                await connection.execute(
                    insert(sets).values(
                        **command.model_dump(),
                        created_by_actor_id=actor_id,
                        updated_by_actor_id=actor_id,
                    )
                )
            except IntegrityError as exc:
                if getattr(exc.orig, "sqlstate", None) == "23505":
                    raise SetError(409, "duplicate_set_id", "Set ID already exists") from exc
                raise
        else:
            if previous.status == "retired":
                raise SetError(409, "retired", "Restore this Set before editing")
            values = dict(payload)
            expected = values.pop("lock_version")
            changed_fields = {k for k, v in values.items() if getattr(previous, k) != v}
            changed = await connection.scalar(
                update(sets)
                .where(sets.c.set_id == set_id, sets.c.lock_version == expected)
                .values(
                    **values,
                    lock_version=sets.c.lock_version + 1,
                    updated_at=func.clock_timestamp(),
                    updated_by_actor_id=actor_id,
                )
                .returning(sets.c.set_id)
            )
            if changed is None:
                raise SetError(409, "stale_version", "Set changed; reload before saving")
        result = await get_set(connection, actor, set_id)
        await write_activity(
            connection,
            actor,
            actor_id,
            set_id,
            key,
            software_version,
            action="set.created" if previous is None else "set.updated",
            details={
                "fields": sorted(changed_fields),
                **(
                    {"previous_source_id": previous.source_id, "source_id": result.source_id}
                    if previous and "source_id" in changed_fields
                    else {}
                ),
                "previous_version": previous.lock_version if previous else None,
                "lock_version": result.lock_version,
            },
        )
        await connection.execute(
            update(commands).where(*criteria).values(response=result.model_dump(mode="json"))
        )
    return result


async def history(engine, actor, set_id, offset, limit):
    authorize(actor, HISTORY)
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="REPEATABLE READ")
        async with connection.begin():
            await get_set(connection, actor, set_id)
            predicate = activity.c.set_id == set_id
            total = await connection.scalar(
                select(func.count()).select_from(activity).where(predicate)
            )
            rows = (
                (
                    await connection.execute(
                        select(activity)
                        .where(predicate)
                        .order_by(activity.c.occurred_at.desc(), activity.c.id.desc())
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .mappings()
                .all()
            )
    return {"items": rows, "total": total, "offset": offset, "limit": limit}
