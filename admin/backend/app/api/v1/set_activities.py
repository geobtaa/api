"""Staff reads of manual curation history and session-protected editor commands."""

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.dependencies import Database, RequestKey, mutation_header
from app.auth import Actor, require_permissions
from app.sets import curation, curation_import, service
from app.sets.curation import (
    ActivityEdit,
    ActivityFields,
    ActivityPage,
    ActivityRecord,
    ActivityType,
    Version,
)
from app.sets.schemas import SetID

router = APIRouter(prefix="/admin", tags=["sets"])
Reader = Annotated[Actor, Depends(require_permissions(service.HISTORY))]
Writer = Annotated[Actor, Depends(require_permissions(service.UPDATE, service.HISTORY))]
internal = APIRouter(dependencies=[Depends(mutation_header)], include_in_schema=False)


class Filters(BaseModel):
    activity_type: ActivityType | None = None
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    order: Literal["asc", "desc"] = "desc"
    offset: Annotated[int, Query(ge=0)] = 0
    limit: Annotated[int, Query(ge=1, le=500)] = 25


@router.get("/activities", operation_id="activities_list", summary="List manual Set activities")
async def index(
    database: Database,
    actor: Reader,
    filters: Annotated[Filters, Depends()],
    set_id: SetID | None = None,
) -> ActivityPage:
    return await curation.page(database, actor, set_id=set_id, **filters.model_dump())


@router.get(
    "/sets/{set_id}/activities",
    operation_id="sets_list_curation_activities",
    summary="List a Set’s manual activities",
)
async def for_set(
    set_id: SetID, database: Database, actor: Reader, filters: Annotated[Filters, Depends()]
) -> ActivityPage:
    return await curation.page(database, actor, set_id=set_id, **filters.model_dump())


class ActivitySet(BaseModel):
    set_id: str
    title: str


@router.get(
    "/activities/sets",
    operation_id="activities_list_sets",
    summary="List Sets with manual activities",
)
async def activity_sets(database: Database, actor: Reader) -> list[ActivitySet]:
    return await curation.set_choices(database, actor)


@router.get(
    "/activities/{activity_id}", operation_id="activities_get", summary="Read a manual Set activity"
)
async def detail(activity_id: UUID, database: Database, actor: Reader) -> ActivityRecord:
    return await curation.detail(database, actor, activity_id)


@internal.post("/sets/{set_id}/activities", status_code=201)
async def add(
    set_id: SetID, command: ActivityFields, database: Database, actor: Writer, key: RequestKey
) -> ActivityRecord:
    return await curation.mutate(database, actor, set_id, command, key, operation="create")


@internal.put("/sets/{set_id}/activities/{activity_id}")
async def edit(
    set_id: SetID,
    activity_id: UUID,
    command: ActivityEdit,
    database: Database,
    actor: Writer,
    key: RequestKey,
) -> ActivityRecord:
    return await curation.mutate(
        database, actor, set_id, command, key, operation="update", activity_id=activity_id
    )


@internal.delete("/sets/{set_id}/activities/{activity_id}")
async def remove(
    set_id: SetID,
    activity_id: UUID,
    command: Version,
    database: Database,
    actor: Writer,
    key: RequestKey,
) -> ActivityRecord:
    return await curation.mutate(
        database, actor, set_id, command, key, operation="delete", activity_id=activity_id
    )


class CsvFile(BaseModel):
    csv: str


@internal.post("/activities/import")
async def import_history(
    command: CsvFile, database: Database, actor: Writer, key: RequestKey
) -> curation_import.ImportReport:
    return await curation_import.import_csv(database, actor, command.csv, key)


router.include_router(internal)
