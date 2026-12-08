"""Atomically apply catalog writes and persist the result for same-command retries."""

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.domain import DomainError
from app.identity.actors import actor_identity
from app.sets.models import commands
from app.sets.service import command_receipt
from app.workflows.catalog import CatalogRecord, catalog


async def mutate(engine, actor, key, operation, workflow_id, command):
    async with engine.begin() as conn:
        actor_id = await actor_identity(conn, actor)
        payload = {
            "operation": operation,
            "workflow_id": workflow_id,
            "command": command.model_dump(mode="json"),
        }
        criteria, replay = await command_receipt(
            conn, actor_id, "workflow-catalog", key, payload, CatalogRecord
        )
        if replay is not None:
            return replay

        target = catalog.c.workflow_id == workflow_id
        if operation == "create":
            statement = insert(catalog).values(**command.model_dump()).on_conflict_do_nothing()
        else:
            current = await conn.scalar(
                select(catalog.c.edit_token).where(target).with_for_update()
            )
            if current is None:
                raise DomainError(404, "not_found", "Workflow not found.")
            if current != command.edit_token:
                raise DomainError(
                    409,
                    "stale_version",
                    "This workflow changed. Reload the catalog before continuing.",
                )
            if operation == "update":
                statement = (
                    update(catalog)
                    .where(target)
                    .values(
                        **command.model_dump(exclude={"edit_token"}),
                        edit_token=func.gen_random_uuid(),
                    )
                )
            elif operation == "delete":
                statement = delete(catalog).where(target)
            else:
                raise ValueError("Unknown catalog operation")

        try:
            row = (await conn.execute(statement.returning(catalog))).mappings().first()
        except IntegrityError as exc:
            if operation == "delete" and getattr(exc.orig, "sqlstate", None) == "23503":
                raise DomainError(
                    409, "workflow_in_use", "A Set or legacy Lifecycle still uses this workflow."
                ) from exc
            raise
        if row is None:
            raise DomainError(409, "duplicate_workflow", "That Workflow ID already exists.")
        result = CatalogRecord.model_validate(row)
        await conn.execute(
            update(commands).where(*criteria).values(response=result.model_dump(mode="json"))
        )
        return result
