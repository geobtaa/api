import os
from pathlib import Path
from runpy import run_path

import asyncpg
import pytest

from app.services.relationship_sync import RELATIONSHIP_FAMILIES


@pytest.mark.asyncio
async def test_relationship_index_handles_new_existing_and_incompatible_indexes():
    url = os.getenv("GEOMG_QUEUE_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set GEOMG_QUEUE_TEST_DATABASE_URL to run against an isolated PostgreSQL service"
        )
    catalog = Path(__file__).resolve().parents[3] / "admin/backend/migrations/catalog"
    migration = run_path(str(catalog / "relationship_index.py"))
    fields = [family[0] for family in RELATIONSHIP_FAMILIES]
    columns = ", ".join(f'"{name}" varchar[]' for name in fields)
    connection = await asyncpg.connect(url)
    try:
        await connection.execute(f"CREATE TEMP TABLE resources (id varchar, {columns})")
        for statement in migration["UPGRADE"]:
            await connection.execute(statement)
        index_name = migration["INDEX_NAME"]
        index_info = """
            SELECT i.indexrelid::oid AS oid, am.amname,
                   ARRAY(SELECT a.attname::text
                         FROM unnest(i.indkey) WITH ORDINALITY k(num, pos)
                         JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.num
                         ORDER BY k.pos) AS fields
            FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            JOIN pg_am am ON am.oid=c.relam
            WHERE i.indexrelid=to_regclass($1) AND i.indrelid='pg_temp.resources'::regclass
                  AND i.indisvalid AND i.indisready
        """
        installed = await connection.fetchrow(index_info, index_name)
        assert installed["amname"] == "gin"
        assert installed["fields"] == fields
        for statement in migration["UPGRADE"]:
            await connection.execute(statement)
        assert await connection.fetchrow(index_info, index_name) == installed

        await connection.execute(f"DROP INDEX pg_temp.{index_name}")
        await connection.execute(f"CREATE INDEX {index_name} ON pg_temp.resources (id)")
        with pytest.raises(asyncpg.RaiseError, match="unexpected index definition"):
            for statement in migration["UPGRADE"]:
                await connection.execute(statement)
    finally:
        await connection.close()
