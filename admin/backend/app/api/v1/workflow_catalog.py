"""Shared descriptive workflow lookup for Set forms."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import Database, mutation_header
from app.auth import Actor, get_current_actor
from app.workflows.catalog import (
    CatalogFields,
    CatalogID,
    ManagedEntry,
    WorkflowCatalogEntry,
    create_entry,
    delete_entry,
    list_catalog,
    update_entry,
)

router = APIRouter(prefix="/admin/workflow-catalog", tags=["workflows"])


@router.get(
    "",
    response_model=list[WorkflowCatalogEntry],
    operation_id="workflow_catalog_list",
    summary="List workflow catalog",
)
async def index(database: Database, actor: Annotated[Actor, Depends(get_current_actor)]):
    if actor.kind != "user" or "sets:read" not in actor.permissions:
        raise HTTPException(403, "Staff Set read permission required")
    return await list_catalog(database)


def administrator(actor: Annotated[Actor, Depends(get_current_actor)]):
    if (
        actor.kind != "user"
        or actor.set_ids is not None
        or not ({"identity:manage", "workflow-catalog:manage"} & actor.permissions)
    ):
        raise HTTPException(403, "Global Workflow catalog administration required")
    return actor


Manager = Annotated[Actor, Depends(administrator)]
writes = [Depends(mutation_header)]


@router.get(
    "/management", response_model=list[ManagedEntry], operation_id="workflow_catalog_management"
)
async def management(database: Database, actor: Manager):
    """List catalog entries and whether existing associations prevent deletion."""
    return await list_catalog(database, management=True)


@router.post(
    "",
    response_model=WorkflowCatalogEntry,
    status_code=201,
    dependencies=writes,
    operation_id="workflow_catalog_create",
)
async def create(command: WorkflowCatalogEntry, database: Database, actor: Manager):
    """Create a descriptive Workflow with a permanent catalog ID."""
    return await create_entry(database, command)


@router.put(
    "/{workflow_id}",
    response_model=WorkflowCatalogEntry,
    dependencies=writes,
    operation_id="workflow_catalog_update",
)
async def edit(workflow_id: CatalogID, command: CatalogFields, database: Database, actor: Manager):
    """Replace the descriptive fields shared by every associated Set."""
    return await update_entry(database, workflow_id, command)


@router.delete(
    "/{workflow_id}",
    response_model=WorkflowCatalogEntry,
    dependencies=writes,
    operation_id="workflow_catalog_delete",
)
async def remove(workflow_id: CatalogID, database: Database, actor: Manager):
    """Delete an unused catalog entry. Existing foreign keys protect all associations."""
    return await delete_entry(database, workflow_id)
