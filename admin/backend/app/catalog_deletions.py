"""Preview and atomically soft-delete a selection and its owned catalog descendants."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import String, any_, bindparam, case, func, insert, literal, select, update
from sqlalchemy.dialects.postgresql import ARRAY

from app.auth import can_delete_catalog
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources import selections
from app.resources.models import projection_requests, resources
from app.resources.search import resource_visible
from app.resources.selection_models import selection_items
from app.resources.service import digest
from app.sets.models import commands, sets
from app.sets.service import command_receipt, set_scope
from app.sources.models import sources
from app.work.models import OPEN, tasks

Kind = Literal["sources", "sets", "resources"]
TABLES = {"sources": sources, "sets": sets, "resources": resources}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    cascade: bool = False
    ids: list[Annotated[str, Field(min_length=1, max_length=512)]] | None = Field(
        default=None, min_length=1, max_length=100
    )
    selection_id: UUID | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if (self.ids is None) == (self.selection_id is None):
            raise ValueError("Provide either ids or selection_id")
        if self.selection_id is not None and (self.kind != "resources" or self.cascade):
            raise ValueError("Saved selections only support Resource deletion without cascade")
        return self


class Confirmation(Selection):
    cascade: bool
    preview_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class Counts(BaseModel):
    sources: int = 0
    sets: int = 0
    resources: int = 0


class Preview(BaseModel):
    counts: Counts
    can_cascade: bool
    sets_with_open_tasks: list[str]
    preview_hash: str


class Deleted(BaseModel):
    counts: Counts
    deleted_at: datetime


def selected(column, ids):
    # A Source may own more children than the PostgreSQL bind parameter limit.
    return column == any_(bindparam(None, list(ids), type_=ARRAY(String)))


async def saved_resources(conn, actor, selection_id, *, lock):
    # Never re-run the search or expand the snapshot into client-supplied IDs.
    await selections.readable(conn, actor, selection_id)
    query = (
        select(
            resources.c.id,
            resources.c.lock_version,
            resources.c.set_id,
            selection_items.c.resource_version,
            selection_items.c.set_id.label("original_set"),
        )
        .join(selection_items, selection_items.c.resource_id == resources.c.id)
        .where(selection_items.c.selection_id == selection_id)
        .order_by(resources.c.id)
    )
    if lock:
        query = query.with_for_update(of=resources)
    rows = (await conn.execute(query)).mappings().all()
    if lock:
        await selections.readable(conn, actor, selection_id)
    if not rows:
        raise DomainError(422, "empty_selection", "Select at least one Resource to delete.")
    selections.require_current(rows)
    return [(r["id"], r["lock_version"]) for r in rows]


async def plan(conn, actor, selection, *, lock=False):
    if not can_delete_catalog(actor, selection.kind):
        raise DomainError(403, "permission_denied", "Catalog deletion permission required")
    kind = selection.kind
    if selection.selection_id is not None:
        rows = await saved_resources(conn, actor, selection.selection_id, lock=lock)
        return Preview(
            counts=Counts(resources=len(rows)),
            can_cascade=False,
            sets_with_open_tasks=[],
            preview_hash=digest([kind, str(selection.selection_id), rows]),
        ), {"resources": rows}
    ids = sorted(set(selection.ids))
    affected = {}
    counts = {}
    for name, table in TABLES.items():
        identifier = next(iter(table.primary_key.columns))
        if name == kind:
            predicate = selected(identifier, ids)
        elif name == "sets" and kind == "sources":
            predicate = selected(sets.c.source_id, ids)
        elif name == "resources" and kind != "resources":
            owners = select(sets.c.set_id).where(selected(sets.c.source_id, ids))
            predicate = (
                resources.c.set_id.in_(owners)
                if kind == "sources"
                else selected(resources.c.set_id, ids)
            )
        else:
            continue
        live = table.c.deleted_at.is_(None)
        if name != kind and not selection.cascade:
            counts[name] = await conn.scalar(
                select(func.count()).select_from(table).where(predicate, live)
            )
            continue
        query = select(identifier, table.c.lock_version).where(predicate, live).order_by(identifier)
        if name == kind == "resources":
            query = query.outerjoin(sets, resources.c.set_id == sets.c.set_id).where(
                resource_visible(actor)
            )
        if name == kind == "sets":
            query = query.where(set_scope(actor))
        if lock:
            query = query.with_for_update(of=table)
        rows = (await conn.execute(query)).all()
        if name == kind and len(rows) != len(ids):
            raise DomainError(
                404, "not_found", "A selected record was deleted or is outside your access"
            )
        affected[name] = [(key, version) for key, version in rows]
        counts[name] = len(rows)
    blocked = []
    if affected.get("sets"):
        blocked = list(
            await conn.scalars(
                select(tasks.c.set_id)
                .where(
                    selected(tasks.c.set_id, (sid for sid, _ in affected["sets"])),
                    tasks.c.status.in_(OPEN),
                )
                .distinct()
                .order_by(tasks.c.set_id)
            )
        )
    return Preview(
        counts=Counts(**counts),
        can_cascade=kind != "resources"
        and all(can_delete_catalog(actor, name) for name, count in counts.items() if count),
        sets_with_open_tasks=blocked,
        preview_hash=digest([kind, selection.cascade, affected, counts]),
    ), affected


async def preview(engine, actor, selection):
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            result, _ = await plan(conn, actor, selection)
            return result


async def commit(engine, actor, command, key):
    if not can_delete_catalog(actor, command.kind):
        raise DomainError(403, "permission_denied", "Catalog deletion permission required")
    async with engine.begin() as conn:
        actor_id = await actor_identity(conn, actor)
        payload = command.model_dump(mode="json", exclude_none=True)
        payload["scope"] = sorted(actor.set_ids) if actor.set_ids is not None else None
        criteria, prior = await command_receipt(
            conn, actor_id, "catalog-deletion", key, payload, Deleted
        )
        if prior:
            if any(
                n and not can_delete_catalog(actor, name)
                for name, n in prior.counts.model_dump().items()
            ):
                raise DomainError(403, "permission_denied", "Catalog deletion permission required")
            return prior
        impact, affected = await plan(conn, actor, command, lock=True)
        if command.cascade and not impact.can_cascade:
            raise DomainError(
                403,
                "permission_denied",
                "Delete permission is required for every affected record type",
            )
        if impact.sets_with_open_tasks:
            raise DomainError(
                409,
                "open_tasks",
                "Resolve open Tasks before deleting these Sets: "
                + ", ".join(impact.sets_with_open_tasks),
            )
        if impact.preview_hash != command.preview_hash:
            raise DomainError(
                409,
                "stale_preview",
                "The selection or its children changed. Review the counts again.",
            )
        when = await conn.scalar(select(func.clock_timestamp()))
        counts = {}
        for name, rows in affected.items():
            if not rows:
                continue
            table = TABLES[name]
            identifier = next(iter(table.primary_key.columns))
            counts[name] = len(rows)
            change = (
                update(table)
                .where(selected(identifier, (key for key, _ in rows)))
                .values(
                    deleted_at=when,
                    updated_at=when,
                    lock_version=table.c.lock_version + 1,
                )
            )
            if name == "resources":
                # Withdraw the public record using the existing versioned projector.
                published = table.c.publication_state == "published"
                changed = (
                    change.values(
                        publication_state=case(
                            (published, "unpublished"), else_=table.c.publication_state
                        ),
                        b1g_publication_state_s=case(
                            (published, "unpublished"), else_=table.c.b1g_publication_state_s
                        ),
                    )
                    .returning(identifier, table.c.lock_version)
                    .cte("deleted_resources")
                )
                await conn.execute(
                    insert(projection_requests).from_select(
                        ["resource_id", "resource_version", "staff_edit"],
                        select(changed.c.id, changed.c.lock_version, literal(True)),
                    )
                )
            else:
                await conn.execute(change.values(updated_by_actor_id=actor_id))
        result = Deleted(counts=Counts(**counts), deleted_at=when)
        await conn.execute(
            update(commands).where(*criteria).values(response=result.model_dump(mode="json"))
        )
        return result
