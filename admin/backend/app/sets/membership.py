"""Explicit representative and current Resource association commands."""

import hashlib
import json
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import String, any_, bindparam, func, insert, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.jobs.models import items, jobs
from app.persistence import actors
from app.resources.intake_models import drafts
from app.resources.models import projection_requests, resources
from app.resources.search import resource_visible
from app.sets.models import commands, sets
from app.sets.schemas import SetID
from app.sets.service import get_set, replay_set, set_scope, visible


class Reasoned(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("reason")
    @classmethod
    def reason_required(cls, value):
        if not value.strip():
            raise ValueError("Reason must be nonblank")
        return value.strip()


class Representative(Reasoned):
    resource_id: str | None = Field(min_length=1, max_length=512)
    lock_version: int = Field(gt=0)


class Association(BaseModel):
    """Routine Set assignment. Older clients may still send reason/confirmed."""

    model_config = ConfigDict(extra="forbid")
    source_set_id: SetID | None = Field(
        description="Current managing Set, or null for a standalone Resource"
    )
    target_set_id: SetID | None = Field(
        description="Destination Set, or null to make the Resource standalone"
    )
    target_source_id: SetID | None = None
    resource_version: int = Field(gt=0)
    reason: str | None = Field(
        default=None, max_length=1000, description="Optional note kept in Activity"
    )
    confirmed: bool | None = Field(default=None, description="Ignored; kept for older clients")

    @field_validator("reason")
    @classmethod
    def optional_reason(cls, value):
        return (value or "").strip() or None


class AssociationResponse(BaseModel):
    resource_id: str
    set_id: SetID | None
    lock_version: int
    source_id: str | None


async def receipt(connection, actor_id, operation, key, payload):
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    criteria = [
        commands.c.actor_id == actor_id,
        commands.c.operation == operation,
        commands.c.idempotency_key == key,
    ]
    await connection.execute(
        pg_insert(commands)
        .values(actor_id=actor_id, operation=operation, idempotency_key=key, request_hash=digest)
        .on_conflict_do_nothing()
    )
    old = (
        (await connection.execute(select(commands).where(*criteria).with_for_update()))
        .mappings()
        .one()
    )
    if old["request_hash"] != digest:
        raise DomainError(409, "idempotency_conflict", "Command key already used")
    return criteria, old["response"]


def has_permission(actor, permission):
    return actor.kind == "user" and {
        permission,
        "resources:read",
        "sets:read",
        "sources:read",
    }.issubset(actor.permissions)


def authorize(actor, permission):
    if not has_permission(actor, permission):
        raise DomainError(403, "permission_denied", "Permission denied")


async def representative(engine, actor, set_id, command, key, software_version):
    authorize(actor, "sets:update")
    async with engine.begin() as connection:
        row = (
            (
                await connection.execute(
                    select(sets).where(sets.c.set_id == set_id, visible(actor)).with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(404, "not_found", "Set not found")
        actor_id = await actor_identity(connection, actor)
        criteria, replay = await receipt(
            connection,
            actor_id,
            f"representative:{set_id}",
            key,
            command.model_dump(mode="json"),
        )
        if replay is not None:
            return await replay_set(connection, replay)
        if row["status"] == "retired" or row["lock_version"] != command.lock_version:
            raise DomainError(409, "stale_version", "Set changed or retired. Reload before editing")
        if command.resource_id is not None:
            resource = await connection.scalar(
                select(resources.c.id)
                .join(sets, sets.c.set_id == resources.c.set_id)
                .where(resources.c.id == command.resource_id, resource_visible(actor))
                .with_for_update(read=True, of=resources)
            )
            if resource is None:
                raise DomainError(
                    422, "invalid_representative", "Choose an accessible managed Resource"
                )
        if command.resource_id == row["represented_by_id"]:
            raise DomainError(422, "no_changes", "Representative is unchanged")
        await connection.execute(
            update(sets)
            .where(sets.c.set_id == set_id)
            .values(
                represented_by_id=command.resource_id,
                lock_version=sets.c.lock_version + 1,
                updated_at=func.clock_timestamp(),
                updated_by_actor_id=actor_id,
            )
        )
        await connection.execute(
            insert(activity).values(
                id=uuid4(),
                set_id=set_id,
                actor_id=actor_id,
                actor_display_name=actor.display_name,
                action="set.representative_changed",
                software_version=software_version,
                correlation_id=uuid4(),
                idempotency_key=key,
                reason=command.reason,
                resource_id=command.resource_id,
                details={
                    "previous_resource_id": row["represented_by_id"],
                    "resource_id": command.resource_id,
                },
            )
        )
        result = (await get_set(connection, actor, set_id)).model_dump(
            mode="json", exclude_computed_fields=True
        )
        await connection.execute(update(commands).where(*criteria).values(response=result))
        return result


STANDALONE_ACCESS = (
    "Removing the Set would hide this Resource from you. Standalone Resources are visible "
    "only to their creator and intake managers. Ask one of them, or move it to another Set."
)


def among(column, identifiers):
    """One array parameter, so selections of any size stay under the driver's argument limit."""
    return column == any_(bindparam(None, list(identifiers), type_=ARRAY(String)))


def keeps_standalone_access(actor, actor_id, created_by_actor_id):
    """Standalone Resources are visible only to their creator and intake managers."""
    return "resources:intake-manage" in actor.permissions or created_by_actor_id == actor_id


async def existing_actor_id(connection, actor):
    """Look up the caller's actor row without creating one (safe in read-only previews)."""
    return await connection.scalar(
        select(actors.c.id).where(
            actors.c.kind == actor.kind, actors.c.subject_key == actor.actor_id
        )
    )


async def complete_intake_assignments(connection, identifiers):
    """Remove assigned catalog drafts from the queue using their original import receipts."""
    await connection.execute(
        update(drafts)
        .where(among(drafts.c.catalog_id, identifiers), drafts.c.assigned_import.is_(None))
        .values(
            assigned_import=select(resources.c.import_id.cast(drafts.c.assigned_import.type))
            .where(resources.c.id == drafts.c.catalog_id)
            .scalar_subquery()
        )
    )


async def busy_resources(connection, identifiers):
    return set(
        await connection.scalars(
            select(items.c.resource_id)
            .join(jobs)
            .where(among(items.c.resource_id, identifiers), jobs.c.state.in_(["queued", "running"]))
        )
    )


def association_events(
    actor,
    actor_id,
    result,
    source_set_id,
    previous_source_id,
    reason,
    key,
    correlation_id,
    software_version,
):
    for set_id in (source_set_id, result["set_id"]):
        if not source_set_id and not result["set_id"]:
            yield {
                "id": uuid4(),
                "actor_id": actor_id,
                "actor_display_name": actor.display_name,
                "action": "resource.updated",
                "software_version": software_version,
                "correlation_id": correlation_id,
                "idempotency_key": key,
                "reason": reason,
                "resource_id": result["resource_id"],
                "details": {"previous_source_id": previous_source_id, **result},
            }
            return
        if set_id is not None:
            yield {
                "id": uuid4(),
                "set_id": set_id,
                "actor_id": actor_id,
                "actor_display_name": actor.display_name,
                "action": "resource.associated",
                "software_version": software_version,
                "correlation_id": correlation_id,
                "idempotency_key": key,
                "reason": reason,
                "resource_id": result["resource_id"],
                "details": {
                    "source_set_id": source_set_id,
                    "target_set_id": result["set_id"],
                    "previous_source_id": previous_source_id,
                    **result,
                },
            }


async def associate(engine, actor, resource_id, command, key, software_version):
    authorize(actor, "resources:associate")
    required_ids = {command.source_set_id, command.target_set_id} - {None}
    async with engine.begin() as connection:
        roots = (
            (
                await connection.execute(
                    select(sets)
                    .where(sets.c.set_id.in_(required_ids), set_scope(actor))
                    .order_by(sets.c.set_id)
                    .with_for_update()
                )
            )
            .mappings()
            .all()
        )
        if len(roots) != len(required_ids) or any(
            root["deleted_at"] and root["set_id"] == command.target_set_id for root in roots
        ):
            raise DomainError(404, "not_found", "Set not found")
        row = (
            (
                await connection.execute(
                    select(resources)
                    .outerjoin(sets, sets.c.set_id == resources.c.set_id)
                    .where(resources.c.id == resource_id, resource_visible(actor))
                    .with_for_update(of=resources)
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(404, "not_found", "Resource not found")
        actor_id = await actor_identity(connection, actor)
        # Replays also require access to the original standalone Resource.
        if (
            command.source_set_id is None
            and row["created_by_actor_id"] != actor_id
            and "resources:intake-manage" not in actor.permissions
        ):
            raise DomainError(404, "not_found", "Resource not found")
        criteria, replay = await receipt(
            connection,
            actor_id,
            f"association:{resource_id}",
            key,
            command.model_dump(mode="json", exclude={"confirmed"}, exclude_unset=True),
        )
        if replay is not None:
            return replay
        if (
            row["lock_version"] != command.resource_version
            or row["set_id"] != command.source_set_id
        ):
            raise DomainError(409, "stale_version", "Resource changed. Reload and try again")
        sources = {root["set_id"]: root["source_id"] for root in roots}
        previous_source = sources.get(command.source_set_id, row["standalone_source_id"])
        next_source = sources.get(command.target_set_id, previous_source)
        if "target_source_id" in command.model_fields_set:
            if command.target_set_id and command.target_source_id != next_source:
                raise DomainError(422, "source_mismatch", "Source must match the Set parent")
            next_source = command.target_source_id
            if next_source:
                from app.sources.service import get_source

                await get_source(connection, actor, next_source)
        if command.source_set_id == command.target_set_id and previous_source == next_source:
            message = (
                "Resource already belongs to this Set"
                if command.target_set_id
                else "Resource is already standalone"
            )
            raise DomainError(422, "no_changes", message)
        if command.target_set_id is None and not keeps_standalone_access(
            actor, actor_id, row["created_by_actor_id"]
        ):
            raise DomainError(409, "standalone_access", STANDALONE_ACCESS)
        if await busy_resources(connection, [resource_id]):
            raise DomainError(
                409, "active_jobs", "Finish or cancel active work before reassignment"
            )
        await connection.execute(
            update(resources)
            .where(resources.c.id == resource_id)
            .values(
                set_id=command.target_set_id,
                standalone_source_id=None if command.target_set_id else next_source,
                lock_version=resources.c.lock_version + 1,
                updated_at=func.clock_timestamp(),
            )
        )
        await connection.execute(
            insert(projection_requests).values(
                resource_id=resource_id, resource_version=command.resource_version + 1
            )
        )
        if (
            command.source_set_id is None
            and command.target_set_id is not None
            and row["import_id"] is not None
        ):
            await complete_intake_assignments(connection, [resource_id])
        correlation_id = uuid4()
        result = {
            "resource_id": resource_id,
            "set_id": command.target_set_id,
            "source_id": next_source,
            "lock_version": command.resource_version + 1,
        }
        await connection.execute(
            insert(activity),
            list(
                association_events(
                    actor,
                    actor_id,
                    result,
                    command.source_set_id,
                    previous_source,
                    command.reason,
                    key,
                    correlation_id,
                    software_version,
                )
            ),
        )
        await connection.execute(update(commands).where(*criteria).values(response=result))
        return result
