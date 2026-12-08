"""Shared descriptive workflow vocabulary for Sets."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, String, Table, Text, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.domain import DomainError
from app.lifecycles.models import lifecycles
from app.persistence import metadata
from app.sets.models import sets

CatalogID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class CatalogFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=250)
    description: str = ""
    acquisition_mode: str = Field(default="", max_length=64)


class WorkflowCatalogEntry(CatalogFields):
    workflow_id: CatalogID


class ManagedEntry(WorkflowCatalogEntry):
    used_by_sets: bool
    used_by_lifecycles: bool


catalog = Table(
    "workflow_catalog",
    metadata,
    Column("workflow_id", String(128), primary_key=True),
    Column("label", String(250), nullable=False),
    Column("description", Text, nullable=False),
    Column("acquisition_mode", String(64), nullable=False),
)


async def list_catalog(engine, *, management=False):
    query = select(catalog).order_by(catalog.c.label, catalog.c.workflow_id)
    if management:
        query = query.add_columns(
            select(sets.c.set_id)
            .where(sets.c.workflow_catalog_id == catalog.c.workflow_id)
            .exists()
            .label("used_by_sets"),
            select(lifecycles.c.lifecycle_id)
            .where(lifecycles.c.workflow_catalog_id == catalog.c.workflow_id)
            .exists()
            .label("used_by_lifecycles"),
        )
    async with engine.connect() as connection:
        return (await connection.execute(query)).mappings().all()


async def require_catalog(connection, workflow_id):
    if workflow_id is not None and not await connection.scalar(
        select(catalog.c.workflow_id)
        .where(catalog.c.workflow_id == workflow_id)
        .with_for_update(read=True, key_share=True)
    ):
        raise DomainError(422, "unknown_workflow", "Choose a workflow from the catalog")


async def create_entry(engine, entry):
    async with engine.begin() as connection:
        result = await connection.execute(
            insert(catalog).values(**entry.model_dump()).on_conflict_do_nothing().returning(catalog)
        )
        row = result.mappings().first()
        if row is None:
            raise DomainError(409, "duplicate_workflow", "That Workflow ID already exists.")
        return row


async def update_entry(engine, workflow_id, fields):
    async with engine.begin() as connection:
        result = await connection.execute(
            update(catalog)
            .where(catalog.c.workflow_id == workflow_id)
            .values(**fields.model_dump())
            .returning(catalog)
        )
        return existing(result)


def existing(result):
    row = result.mappings().first()
    if row is None:
        raise DomainError(404, "not_found", "Workflow not found.")
    return row


async def delete_entry(engine, workflow_id):
    try:
        async with engine.begin() as connection:
            result = await connection.execute(
                delete(catalog).where(catalog.c.workflow_id == workflow_id).returning(catalog)
            )
            return existing(result)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23503":
            raise DomainError(
                409, "workflow_in_use", "A Set or legacy Lifecycle still uses this workflow."
            ) from exc
        raise
