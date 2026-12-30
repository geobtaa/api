"""Versioned publication changes for the Resources managed by a Source, Set or search selection."""

from collections import Counter
from typing import Literal
from uuid import uuid4, uuid5

from pydantic import BaseModel, Field
from sqlalchemy import String, any_, bindparam, func, insert, select, update
from sqlalchemy.dialects.postgresql import ARRAY

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources import exclusion_reports, selections
from app.resources.editor import can_bulk_edit, publication_problems
from app.resources.models import projection_requests, resources
from app.resources.schemas import PublicationRequest, PublicationState
from app.resources.search import resource_visible
from app.resources.selection_models import selection_items
from app.resources.service import can_change_publication, digest, publication_options
from app.resources.validation import PUBLICATION_REQUIRED
from app.sets.models import sets
from app.sets.service import command_receipt, set_scope
from app.sources.service import get_source

Kind = Literal["sources", "sets", "selections"]


class PublicationSummary(BaseModel):
    counts: dict[PublicationState, int]
    excluded: int
    restorable: int
    exclusion_reasons: dict[str, int]
    revision: str


class GroupPublicationChange(PublicationRequest):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class IncompleteResource(BaseModel):
    resource_id: str
    missing: list[str]


class GroupPublicationResult(BaseModel):
    changed: int
    target: PublicationState
    # Defaults let receipts saved before these fields existed replay.
    incomplete: int = Field(
        default=0, description="Resources left unchanged because required metadata is missing"
    )
    incomplete_resources: list[IncompleteResource] = Field(
        default=[],
        description="Sample of incomplete Resources and their missing fields",
    )
    report_url: str | None = Field(default=None, exclude_if=lambda v: v is None)


def allowed(actor):
    return (
        can_change_publication(actor)
        and can_bulk_edit(actor)
        and {"sets:read", "sources:read"}.issubset(actor.permissions)
    )


def selected(column, ids):
    # One array parameter even when the Source contains many thousands of Resources.
    return column == any_(bindparam(None, ids, type_=ARRAY(String)))


async def plan(conn, actor, kind: Kind, identifier, *, lock=False):
    if not allowed(actor):
        raise DomainError(403, "permission_denied", "Bulk and published editing access required")
    if kind == "selections":
        await selections.readable(conn, actor, identifier)
        members = selection_items.c.selection_id == identifier
        owner = sets.c.set_id.in_(select(selection_items.c.set_id).where(members))
    elif kind == "sources":
        await get_source(conn, actor, identifier, lock=lock)
        owner = sets.c.source_id == identifier
    else:
        owner = sets.c.set_id == identifier
    query = select(sets.c.set_id).where(owner).order_by(sets.c.set_id)
    # A Source retains its accessible Resources even if a managing Set was deleted.
    if kind == "sources":
        query = query.where(set_scope(actor))
    elif kind == "sets":
        query = query.where(sets.c.deleted_at.is_(None))
    managers = list(await conn.scalars(query.with_for_update() if lock else query))
    if kind == "sets" and (
        not managers or actor.set_ids is not None and identifier not in actor.set_ids
    ):
        raise DomainError(404, "not_found", "Set not found")

    query = (
        select(
            resources.c.id,
            resources.c.set_id,
            resources.c.lock_version,
            resources.c.publication_state,
        )
        .where(resources.c.deleted_at.is_(None))
        .order_by(resources.c.id)
    )
    if kind == "selections":
        query = (
            query.join(selection_items, selection_items.c.resource_id == resources.c.id)
            .where(members)
            .add_columns(
                selection_items.c.resource_version, selection_items.c.set_id.label("original_set")
            )
        )
    elif kind == "sources":
        query = query.outerjoin(sets, sets.c.set_id == resources.c.set_id).where(
            resource_visible(actor),
            selected(resources.c.set_id, managers)
            | ((resources.c.set_id.is_(None)) & (resources.c.standalone_source_id == identifier)),
        )
    else:
        query = query.where(selected(resources.c.set_id, managers))
    if lock:
        query = query.with_for_update(of=resources)
    rows = (await conn.execute(query)).mappings().all()
    if kind == "selections":
        if lock:
            await selections.readable(conn, actor, identifier)
        selections.require_current(rows)
    eligible = []
    retired = []
    reasons = Counter()
    for row in rows:
        _, blocker = publication_options(actor, row)
        if blocker:
            reasons[blocker] += 1
            if row["publication_state"] == "retired":
                retired.append(row)
        else:
            eligible.append(row)
    summary = PublicationSummary(
        counts=Counter(r["publication_state"] for r in eligible),
        excluded=reasons.total(),
        restorable=len(retired),
        exclusion_reasons=reasons,
        revision=digest(
            [
                kind,
                str(identifier),
                managers,
                sorted(actor.set_ids) if actor.set_ids is not None else None,
                [(r["id"], r["set_id"], r["lock_version"], r["publication_state"]) for r in rows],
            ]
        ),
    )
    return summary, eligible, retired


async def preview(engine, actor, kind, identifier):
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="REPEATABLE READ")
        summary, _, _ = await plan(conn, actor, kind, identifier)
        return summary


async def incomplete_resources(conn, ids):
    """Map each Resource that cannot be published to the required fields it lacks."""
    # Read descriptive fields only on publish, in bounded batches.
    rows = await conn.stream(
        select(resources.c.id, *(resources.c[name] for name in sorted(PUBLICATION_REQUIRED)))
        .where(selected(resources.c.id, ids))
        .order_by(resources.c.id)
    )
    return {
        row["id"]: problems
        async for row in rows.mappings()
        if (problems := publication_problems(row))
    }


async def change(engine, actor, kind, identifier, command, key, version):
    async with engine.begin() as conn:
        if not allowed(actor):
            raise DomainError(
                403, "permission_denied", "Bulk and published editing access required"
            )
        actor_id = await actor_identity(conn, actor)
        operation = f"{kind}:publication:{identifier}"
        criteria, prior = await command_receipt(
            conn,
            actor_id,
            operation,
            key,
            {
                **command.model_dump(exclude_unset=True),
                "scope": sorted(actor.set_ids) if actor.set_ids is not None else None,
            },
            GroupPublicationResult,
        )
        if prior:
            if kind == "selections":
                await selections.readable(conn, actor, identifier)
            return prior
        summary, eligible, retired = await plan(conn, actor, kind, identifier, lock=True)
        if command.revision != summary.revision:
            raise DomainError(
                409, "stale_preview", "Resources changed. Refresh the counts and try again."
            )
        target = command.target
        changed = (
            retired
            if command.restore_retired
            else [row for row in eligible if row["publication_state"] != target]
        )
        incomplete = {}
        if changed and target == "published":
            incomplete = await incomplete_resources(conn, [row["id"] for row in changed])
            changed = [row for row in changed if row["id"] not in incomplete]
        ids = [row["id"] for row in changed]
        if ids:
            updated = (
                update(resources)
                .where(selected(resources.c.id, ids))
                .values(
                    publication_state=target,
                    b1g_publication_state_s=target,
                    lock_version=resources.c.lock_version + 1,
                    updated_at=func.clock_timestamp(),
                    gbl_mdModified_dt=func.timezone("UTC", func.clock_timestamp()),
                )
                .returning(resources.c.id, resources.c.lock_version)
                .cte("updated")
            )
            await conn.execute(
                insert(projection_requests).from_select(
                    ["resource_id", "resource_version"],
                    select(updated.c.id, updated.c.lock_version),
                )
            )
            event_scope = uuid5(key, operation)
            for offset in range(0, len(changed), 500):
                await conn.execute(
                    insert(activity),
                    [
                        dict(
                            id=uuid4(),
                            set_id=row["set_id"],
                            resource_id=row["id"] if row["set_id"] is None else None,
                            actor_id=actor_id,
                            actor_display_name=actor.display_name,
                            action="resource.updated",
                            software_version=version,
                            correlation_id=key,
                            idempotency_key=uuid5(event_scope, row["id"]),
                            details={
                                "resource_id": row["id"],
                                "fields": ["b1g_publication_state_s", "publication_state"],
                                "from": row["publication_state"],
                                "to": target,
                                "lock_version": row["lock_version"] + 1,
                                "scope": kind,
                                "scope_id": str(identifier),
                            },
                        )
                        for row in changed[offset : offset + 500]
                    ],
                )
        result = GroupPublicationResult(
            changed=len(changed),
            target=target,
            incomplete=len(incomplete),
            incomplete_resources=[
                IncompleteResource(resource_id=rid, missing=missing)
                for rid, missing in list(incomplete.items())[: exclusion_reports.INLINE_LIMIT]
            ],
        )
        excluded = [
            (rid, "Complete these fields and publish again: " + ", ".join(missing))
            for rid, missing in incomplete.items()
        ]
        if not command.restore_retired:
            excluded.extend(
                (row["id"], "Restore this retired Resource to draft first.") for row in retired
            )
        await exclusion_reports.save(conn, criteria, result, key, operation, excluded)
        return result
