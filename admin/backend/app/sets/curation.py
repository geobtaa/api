"""Manually recorded Set activities. Mutations only affect the entry and its retry receipt."""

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, insert, select, update

from app.domain import DomainError
from app.identity.actors import actor_identity
from app.sets import service
from app.sets.models import commands, sets
from app.sets.models import set_activities as entries

ActivityType = Literal[
    "harvest", "acquisition", "ingest", "review", "enrich", "update", "retire", "other"
]
Count = Annotated[int, Field(strict=True, ge=0, le=2147483647)]


class ActivityFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: dt.date
    activity_type: ActivityType
    notes: Annotated[str, Field(pattern=r"^[^\x00]*$")] | None = None
    new_records: Count | None = None
    retired_records: Count | None = None

    @field_validator("date", mode="before")
    @classmethod
    def calendar_date(cls, value):
        if isinstance(value, str) and dt.date.fromisoformat(value).isoformat() == value:
            return value
        if type(value) is dt.date:
            return value
        raise ValueError("Use a calendar date in YYYY-MM-DD format")


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lock_version: int = Field(strict=True, ge=1)


class ActivityEdit(ActivityFields, Version):
    """Replace the five editable fields at the specified version."""


class ActivityRecord(ActivityEdit):
    activity_id: UUID
    set_id: str
    set_title: str
    created_at: dt.datetime
    updated_at: dt.datetime


class ActivityPage(BaseModel):
    items: list[ActivityRecord]
    total: int
    offset: int
    limit: int


def visible(actor):
    predicate = service.visible(actor)
    if "sets:retired-read" not in actor.permissions:
        predicate &= sets.c.status != "retired"
    return predicate


def records(actor):
    return select(entries, sets.c.title.label("set_title")).join(sets).where(visible(actor))


async def set_choices(engine, actor):
    service.authorize(actor, service.HISTORY)
    query = (
        select(sets.c.set_id, sets.c.title)
        .where(
            visible(actor),
            select(entries.c.activity_id).where(entries.c.set_id == sets.c.set_id).exists(),
        )
        .order_by(func.lower(sets.c.title), sets.c.set_id)
    )
    async with engine.connect() as conn:
        return (await conn.execute(query)).mappings().all()


async def require_set(conn, actor, set_id, *, lock=False):
    query = select(sets.c.title).where(visible(actor), sets.c.set_id == set_id)
    if lock:
        query = query.with_for_update(read=True)
    title = await conn.scalar(query)
    if title is None:
        raise DomainError(404, "not_found", "Set not found or inaccessible")
    return title


async def page(engine, actor, *, set_id, activity_type, date_from, date_to, order, offset, limit):
    service.authorize(actor, service.HISTORY)
    if date_from and date_to and date_from > date_to:
        raise DomainError(422, "invalid_range", "Start date must precede or equal end date")
    query = records(actor)
    if set_id is not None:
        query = query.where(entries.c.set_id == set_id)
    if activity_type:
        query = query.where(entries.c.activity_type == activity_type)
    if date_from:
        query = query.where(entries.c.date >= date_from)
    if date_to:
        query = query.where(entries.c.date <= date_to)
    sort = [entries.c.date, entries.c.activity_id]
    if order == "desc":
        sort = [column.desc() for column in sort]
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            if set_id is not None:
                await require_set(conn, actor, set_id)
            total = await conn.scalar(select(func.count()).select_from(query.subquery()))
            rows = await conn.execute(query.order_by(*sort).offset(offset).limit(limit))
            return ActivityPage(
                items=rows.mappings().all(), total=total, offset=offset, limit=limit
            )


async def detail(engine, actor, activity_id):
    service.authorize(actor, service.HISTORY)
    async with engine.connect() as conn:
        row = (
            (await conn.execute(records(actor).where(entries.c.activity_id == activity_id)))
            .mappings()
            .first()
        )
    if row is None:
        raise DomainError(404, "not_found", "Activity not found or inaccessible")
    return ActivityRecord(**row)


async def mutate(engine, actor, set_id, command, key, *, operation, activity_id=None):
    service.authorize(actor, service.HISTORY, service.UPDATE)
    async with engine.begin() as conn:
        title = await require_set(conn, actor, set_id, lock=True)
        actor_id = await actor_identity(conn, actor)
        payload = {
            "set_id": set_id,
            "activity_id": str(activity_id) if activity_id else None,
            "command": command.model_dump(mode="json"),
        }
        criteria, replay = await service.command_receipt(
            conn, actor_id, f"curation:{operation}", key, payload, ActivityRecord
        )
        if replay is not None:
            return replay
        if operation == "create":
            statement = insert(entries).values(set_id=set_id, **command.model_dump())
        else:
            target = (entries.c.set_id == set_id) & (entries.c.activity_id == activity_id)
            version = await conn.scalar(
                select(entries.c.lock_version).where(target).with_for_update()
            )
            if version is None:
                raise DomainError(404, "not_found", "Activity not found on this Set")
            if version != command.lock_version:
                raise DomainError(
                    409, "stale_version", "This activity changed. Reload before saving."
                )
            if operation == "update":
                statement = (
                    update(entries)
                    .where(target)
                    .values(
                        **command.model_dump(exclude={"lock_version"}),
                        lock_version=version + 1,
                        updated_at=func.clock_timestamp(),
                    )
                )
            else:
                statement = delete(entries).where(target)
        row = (await conn.execute(statement.returning(entries))).mappings().one()
        result = ActivityRecord(**row, set_title=title)
        await conn.execute(
            update(commands).where(*criteria).values(response=result.model_dump(mode="json"))
        )
        return result
