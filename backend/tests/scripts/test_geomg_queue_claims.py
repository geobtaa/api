import os
from datetime import datetime, timezone
from pathlib import Path
from runpy import run_path

import asyncpg
import pytest

from scripts import project_geomg_edits as projector


@pytest.mark.asyncio
async def test_staff_projection_precedes_bulk_and_honors_retry_lease():
    url = os.getenv("GEOMG_QUEUE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set GEOMG_QUEUE_TEST_DATABASE_URL to an isolated PostgreSQL service")
    connection = await asyncpg.connect(url)
    try:
        await connection.execute("""
            CREATE TEMP TABLE resource_projection_requests (
                resource_id text, resource_version int, visible_at timestamptz,
                next_attempt_at timestamptz, created_at timestamptz DEFAULT now()
            );
            CREATE TEMP TABLE resources (
                id text, lock_version int, publication_state text, gbl_suppressed_b boolean,
                deleted_at timestamptz
            );
            CREATE TEMP TABLE alpha_bridge_state (resource_id text, resource_version int);
            INSERT INTO resources VALUES
                ('feed',2,'published',false),('delta',3,'published',false),('staff',3,'published',false);
            INSERT INTO alpha_bridge_state VALUES ('feed',2),('delta',3),('staff',2);
            INSERT INTO resource_projection_requests(resource_id,resource_version,next_attempt_at)
                VALUES ('feed',2,now()-interval '1 hour'),('staff',3,now()),('delta',3,now());
            UPDATE resource_projection_requests SET created_at='2000-01-01'
            WHERE resource_id='feed';
        """)
        schema = (
            Path(__file__).resolve().parents[3]
            / "admin/backend/migrations/catalog/queue_priority.py"
        )
        async with connection.transaction():
            for statement in run_path(str(schema))["UPGRADE"]:
                await connection.execute(statement.replace("public.", "pg_temp."))

        # A staff creation after migration has no Bridge row. A later accepted
        # Bridge version must reclassify its request in the same transaction.
        await connection.execute("""
            INSERT INTO resources VALUES ('new',1,'published',false);
            INSERT INTO resource_projection_requests(resource_id,resource_version,next_attempt_at)
                VALUES ('new',1,now());
        """)
        assert await connection.fetchval(
            "SELECT staff_edit FROM resource_projection_requests WHERE resource_id='new'"
        )
        await connection.execute("INSERT INTO alpha_bridge_state VALUES ('new',1)")
        assert not await connection.fetchval(
            "SELECT staff_edit FROM resource_projection_requests WHERE resource_id='new'"
        )
        await connection.execute("DELETE FROM alpha_bridge_state WHERE resource_id='new'")
        assert await connection.fetchval(
            "SELECT staff_edit FROM resource_projection_requests WHERE resource_id='new'"
        )
        await connection.execute("UPDATE resources SET lock_version=2 WHERE id='new'")
        cutoff = datetime(2020, 1, 1, tzinfo=timezone.utc)
        ordered = str(projector.claim_next_projection(cutoff)).replace("public.", "pg_temp.")
        claim = ordered.replace(":baseline_end", "$1")
        plain = (
            str(projector.claim_next_projection(None))
            .replace("public.", "pg_temp.")
            .replace(":baseline_end", "$1")
        )
        bulk = (
            str(projector.claim_next_projection(None, more_of_priority=False))
            .replace(":staff_priority", "$2")
            .replace("public.", "pg_temp.")
            .replace(":baseline_end", "$1")
        )
        probe = connection.transaction()
        await probe.start()
        try:
            # Simulate an editor committing while the worker fills its current bulk batch.
            await connection.execute("""
                INSERT INTO resources SELECT 'more-'||i,1,'published',false
                    FROM generate_series(1,20) i;
                INSERT INTO alpha_bridge_state SELECT 'more-'||i,1 FROM generate_series(1,20) i;
                INSERT INTO resource_projection_requests
                    (resource_id,resource_version,next_attempt_at)
                    SELECT 'more-'||i,1,now() FROM generate_series(1,20) i;
            """)
            extra = await connection.fetch(bulk, None, False)
            assert len(extra) == projector.BULK_BATCH_SIZE - 1
            assert not any(r["staff_edit"] for r in extra)
            assert (await connection.fetchrow(plain, None))["resource_id"] == "staff"
            # A genuine interactive edit never fills its batch with waiting imports.
            assert not await connection.fetch(bulk, None, True)
            await connection.execute(
                "DELETE FROM alpha_bridge_state WHERE resource_id LIKE 'more-%'"
            )
            staff_batch = await connection.fetch(bulk, None, True)
            assert staff_batch and all(r["staff_edit"] for r in staff_batch)
        finally:
            await probe.rollback()
        trial = connection.transaction()
        await trial.start()
        try:
            assert (await connection.fetchrow(plain, None))["resource_id"] == "staff"
            assert (await connection.fetchrow(plain, None))["resource_id"] == "feed"
        finally:
            await trial.rollback()
        staff = await connection.fetchrow(claim, cutoff)
        delta = await connection.fetchrow(claim, cutoff)
        feed = await connection.fetchrow(claim, cutoff)
        assert (
            delta["resource_id"] == "delta" and not delta["staff_edit"] and delta["after_baseline"]
        )
        assert not feed["after_baseline"]
        assert staff["resource_id"] == "staff" and staff["staff_edit"]
        assert feed["resource_id"] == "feed" and not feed["staff_edit"]
        assert await connection.fetchrow(claim, cutoff) is None
    finally:
        await connection.close()
