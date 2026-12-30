"""Batch Set reassignment for the Resources in a saved selection."""

from collections import Counter
from uuid import uuid5

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, insert, select, update

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources import exclusion_reports, selections
from app.resources.group_publication import selected
from app.resources.models import projection_requests, resources
from app.resources.selection_models import selection_items
from app.sets.membership import (
    association_events,
    authorize,
    busy_resources,
    complete_intake_assignments,
    keeps_standalone_access,
)
from app.sets.models import sets
from app.sets.schemas import SetID
from app.sets.service import command_receipt, set_scope

STALE = "Changed since the selection was saved. Select this Resource again."
BUSY = "An attachment is pending. Wait for the upload to finish and select the Resource again."
HIDDEN = "Would become standalone and hidden from you; ask its creator or an intake manager"


class GroupAssociation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_set_id: SetID | None = Field(
        description="Destination Set, or null to make every selected Resource standalone"
    )


class Exclusion(BaseModel):
    resource_id: str
    reason: str


class GroupAssociationResult(BaseModel):
    target_set_id: SetID | None
    changed: int
    unchanged: int
    excluded: int
    exclusion_reasons: dict[str, int]
    exclusions: list[Exclusion]
    report_url: str | None = Field(default=None, exclude_if=lambda v: v is None)


async def associate_selection(engine, actor, selection_id, command, key, software_version):
    """Move every eligible selected Resource; report the rest per row. IDs never change."""
    authorize(actor, "resources:associate")
    async with engine.begin() as conn:
        actor_id = await actor_identity(conn, actor)
        operation = f"selections:set:{selection_id}"
        criteria, prior = await command_receipt(
            conn,
            actor_id,
            operation,
            key,
            {
                **command.model_dump(),
                "scope": sorted(actor.set_ids) if actor.set_ids is not None else None,
            },
            GroupAssociationResult,
        )
        if prior:
            await selections.readable(conn, actor, selection_id)
            return prior
        await selections.readable(conn, actor, selection_id)
        target = command.target_set_id
        members = selection_items.c.selection_id == selection_id
        current_sets = select(resources.c.set_id).join(
            selection_items, selection_items.c.resource_id == resources.c.id
        )
        # Lock every Set involved in Set ID order, matching single reassignment.
        involved = sets.c.set_id.in_(current_sets.where(members))
        if target is not None:
            involved |= sets.c.set_id == target
        roots = {
            row["set_id"]: row
            for row in (
                await conn.execute(
                    select(sets.c.set_id, sets.c.source_id, sets.c.deleted_at)
                    .where(involved, set_scope(actor))
                    .order_by(sets.c.set_id)
                    .with_for_update()
                )
            ).mappings()
        }
        if target is not None and (target not in roots or roots[target]["deleted_at"]):
            raise DomainError(404, "not_found", "Set not found")
        rows = (
            (
                await conn.execute(
                    select(
                        resources.c.id,
                        resources.c.set_id,
                        resources.c.standalone_source_id,
                        resources.c.lock_version,
                        resources.c.import_id,
                        resources.c.created_by_actor_id,
                        selection_items.c.resource_version,
                        selection_items.c.set_id.label("original_set"),
                    )
                    .join(selection_items, selection_items.c.resource_id == resources.c.id)
                    .where(members, resources.c.deleted_at.is_(None))
                    .order_by(resources.c.id)
                    .with_for_update(of=resources)
                )
            )
            .mappings()
            .all()
        )
        busy = await busy_resources(conn, [row["id"] for row in rows])
        changed, exclusions, unchanged = [], [], 0
        for row in rows:
            if row["set_id"] == target:
                unchanged += 1
            elif (
                row["resource_version"] != row["lock_version"]
                or row["original_set"] != row["set_id"]
            ):
                exclusions.append(Exclusion(resource_id=row["id"], reason=STALE))
            elif row["id"] in busy:
                exclusions.append(Exclusion(resource_id=row["id"], reason=BUSY))
            elif target is None and not keeps_standalone_access(
                actor, actor_id, row["created_by_actor_id"]
            ):
                exclusions.append(Exclusion(resource_id=row["id"], reason=HIDDEN))
            else:
                changed.append(row)
        if changed:
            ids = [row["id"] for row in changed]
            moved = (
                update(resources)
                .where(selected(resources.c.id, ids))
                .values(
                    set_id=target,
                    standalone_source_id=None
                    if target
                    else select(sets.c.source_id)
                    .where(sets.c.set_id == resources.c.set_id)
                    .scalar_subquery(),
                    lock_version=resources.c.lock_version + 1,
                    updated_at=func.clock_timestamp(),
                )
                .returning(resources.c.id, resources.c.lock_version)
                .cte("moved")
            )
            await conn.execute(
                insert(projection_requests).from_select(
                    ["resource_id", "resource_version"], select(moved.c.id, moved.c.lock_version)
                )
            )
            if target is not None:
                first = [r["id"] for r in changed if r["set_id"] is None and r["import_id"]]
                if first:
                    await complete_intake_assignments(conn, first)
            event_scope = uuid5(key, operation)
            events = []
            for row in changed:
                events.extend(
                    association_events(
                        actor,
                        actor_id,
                        {
                            "resource_id": row["id"],
                            "set_id": target,
                            "source_id": roots[target or row["set_id"]]["source_id"],
                            "lock_version": row["lock_version"] + 1,
                        },
                        row["set_id"],
                        roots[row["set_id"]]["source_id"]
                        if row["set_id"]
                        else row["standalone_source_id"],
                        None,
                        uuid5(event_scope, row["id"]),
                        key,
                        software_version,
                    )
                )
            for offset in range(0, len(events), 500):
                await conn.execute(insert(activity), events[offset : offset + 500])
        result = GroupAssociationResult(
            target_set_id=target,
            changed=len(changed),
            unchanged=unchanged,
            excluded=len(exclusions),
            exclusion_reasons=Counter(item.reason for item in exclusions),
            exclusions=exclusions[: exclusion_reports.INLINE_LIMIT],
        )
        await exclusion_reports.save(
            conn,
            criteria,
            result,
            key,
            operation,
            [(item.resource_id, item.reason) for item in exclusions],
        )
        return result
