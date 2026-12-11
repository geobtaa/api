"""Explicit local/test migrations. Production remains behind DEC-005/DEC-009."""

import asyncio
from importlib import import_module

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.persistence import metadata

# Import each model module to register its tables with the shared migration metadata.
for module_name in (
    "app.identity.models",
    "app.jobs.models",
    "app.lifecycles.models",
    "app.resources.association_models",
    "app.resources.bulk_models",
    "app.resources.intake_models",
    "app.resources.models",
    "app.resources.selection_models",
    "app.sets.models",
    "app.sources.models",
    "app.work.models",
    "app.workflows.catalog",
    "app.workflows.models",
):
    import_module(module_name)

if get_settings().app_env not in {"development", "test"}:
    raise RuntimeError("Production migrations require closed DEC-005/DEC-009 gates")


def run(connection):
    in_transaction = connection.in_transaction()
    version_table = (
        "geomg_alembic_version"
        if connection.exec_driver_sql(
            "SELECT to_regclass('geomg_alembic_version') IS NOT NULL"
        ).scalar()
        else "alembic_version"
    )
    if not in_transaction:
        connection.commit()
    context.configure(
        connection=connection,
        version_table=version_table,
        target_metadata=metadata,
        include_object=lambda obj, name, type_, reflected, compare_to: (
            not (type_ == "table" and reflected and name not in metadata.tables)
        ),
    )
    with context.begin_transaction():
        context.run_migrations()


async def migrate():
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run)
    finally:
        await engine.dispose()


if context.config.attributes.get("connection") is not None:
    run(context.config.attributes["connection"])
else:
    asyncio.run(migrate())
