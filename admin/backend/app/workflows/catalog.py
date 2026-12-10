"""Shared descriptive workflow vocabulary for Sets."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, String, Table, Text, Uuid, func, select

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


class CatalogVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_token: UUID


class CatalogEdit(CatalogFields, CatalogVersion):
    pass


class CatalogRecord(WorkflowCatalogEntry, CatalogVersion):
    pass


class ManagedEntry(CatalogRecord):
    used_by_sets: bool
    used_by_lifecycles: bool


catalog = Table(
    "workflow_catalog",
    metadata,
    Column("edit_token", Uuid, nullable=False, server_default=func.gen_random_uuid()),
    Column("workflow_id", String(128), primary_key=True),
    Column("label", String(250), nullable=False),
    Column("description", Text, nullable=False),
    Column("acquisition_mode", String(64), nullable=False),
)


async def list_catalog(engine, *, management=False):
    query = select(*(catalog.c[name] for name in WorkflowCatalogEntry.model_fields)).order_by(
        catalog.c.label, catalog.c.workflow_id
    )
    if management:
        query = query.add_columns(
            catalog.c.edit_token,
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
