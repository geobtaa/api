from typing import Annotated

from fastapi import APIRouter, Depends

from app import catalog_deletions as service
from app.api.dependencies import Database, RequestKey, mutation_header
from app.auth import Actor, get_current_actor

router = APIRouter(prefix="/admin/catalog-deletions", tags=["catalog deletions"])
Staff = Annotated[Actor, Depends(get_current_actor)]


@router.post(
    "/preview",
    response_model=service.Preview,
    operation_id="catalog_deletion_preview",
    summary="Preview catalog deletion",
)
async def preview(command: service.Selection, actor: Staff, database: Database):
    """Count selected records and their currently undeleted descendants."""
    return await service.preview(database, actor, command)


@router.post(
    "",
    response_model=service.Deleted,
    dependencies=[Depends(mutation_header)],
    operation_id="catalog_deletion_commit",
    summary="Confirm catalog deletion",
)
async def commit(command: service.Confirmation, actor: Staff, database: Database, key: RequestKey):
    """Confirm the reviewed selection, optionally including its catalog descendants."""
    return await service.commit(database, actor, command, key)
