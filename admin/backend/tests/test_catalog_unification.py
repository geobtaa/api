import asyncio
import json
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from app.config import get_test_database_url
from app.resources import unify


@pytest.mark.integration
@pytest.mark.parametrize(
    "older_catalog",
    [
        None,
        "queue_priority_01",
        "relationship_gin_01",
        "managed_assets_01",
        "asset_prefix_01",
        "source_fields_01",
        "asset_verify_01",
        "catalog_asset_source_01",
        "set_activities_01",
        "catalog_asset_activity_01",
        "workflow_catalog_02",
        "workflow_catalog_03",
        "catalog_deletions_01",
    ],
)
async def test_adoption_preserves_native_rows_associations_and_dependent_fk(
    older_catalog, monkeypatch
):
    url = get_test_database_url()
    if not url:
        pytest.skip("Requires disposable PostgreSQL")
    # The in-place command explicitly targets public. Give it a private disposable
    # database so it exercises that actual entry point and never touches another test.
    base = make_url(url).set(drivername="postgresql")
    control = await asyncpg.connect(base.render_as_string(hide_password=False))
    name = "geomg_test_unify_" + uuid4().hex
    try:
        await control.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        conn = await asyncpg.connect(base.set(database=name).render_as_string(hide_password=False))
        try:
            await conn.execute(
                (Path(__file__).parent / "fixtures/data_api_shared_schema.sql").read_text()
            )
            vocab = json.loads((unify.ROOT / "contracts/distribution_types.json").read_text())
            await conn.executemany(
                """INSERT INTO distribution_types(id,name,distribution_type,distribution_uri)
                VALUES($1,$2,$3,$4)""",
                [(x["id"], x["name"], x["distribution_type"], x["uri"]) for x in vocab],
            )
            await conn.execute("""INSERT INTO resources(id,publication_state,dct_title_s)
                VALUES('pilot','published','Pilot title'),('existing','draft','Existing draft'),
                      ('unknown','unpublished','Unmapped');
                CREATE TABLE dependent(record_id varchar REFERENCES resources(id));
                INSERT INTO dependent VALUES('pilot');
                INSERT INTO resource_distributions(resource_id,distribution_type_id,url,
                    position,import_distribution_id)
                VALUES('pilot',1,'https://example.test/2',2,'legacy-2'),
                      ('pilot',1,'https://example.test/1',1,'legacy-1');""")
            before = await unify.inventory(conn, ["pilot"])
            native = await conn.fetchval("SELECT 'public.resources'::regclass::oid")
            scope = {
                "sources": [["s", "Source"]],
                "sets": [["managed", "s", "Set", "active"]],
                "members": [["existing", "managed", "s"]],
            }

            async def run(key=None, connection=conn):
                return await unify.migrate(
                    connection,
                    scope,
                    ["pilot"],
                    "scope",
                    before["pilot_rows"],
                    expected_db=name,
                    confirmation=key,
                )

            preview = await run()
            with pytest.raises(ValueError, match="Preview changed"):
                await run("stale")
            assert not await conn.fetchval("SELECT to_regclass('public.actors') IS NOT NULL")
            async with conn.transaction():
                with pytest.raises(ValueError, match="Set and Source identities"):
                    await unify.migrate(
                        conn,
                        {**scope, "members": [["existing", "managed", "wrong"]]},
                        ["pilot"],
                        "scope",
                        before["pilot_rows"],
                        expected_db=name,
                        confirmation=preview["preview_sha256"],
                    )
            assert not await conn.fetchval("SELECT to_regclass('public.actors') IS NOT NULL")
            if older_catalog:
                with monkeypatch.context() as old:
                    old.setattr(unify, "ASSET_JOBS_DDL", ())
                    old.setattr(unify, "ASSET_INBOX_DDL", ())
                    old.setattr(unify, "SET_NOTES_DDL", ())
                    old.setattr(unify, "DERIVATION_DDL", ())
                    old.setattr(unify, "PROFILE_DDL", ())
                    old.setattr(unify, "RESOURCE_CODE_DDL", ())
                    old.setattr(unify, "SET_METADATA_DDL", ())
                    if older_catalog != "catalog_deletions_01":
                        old.setattr(unify, "CATALOG_DELETIONS_DDL", ())
                    old.setattr(unify, "REVISION", older_catalog)
                    if older_catalog not in {"catalog_deletions_01", "workflow_catalog_03"}:
                        old.setattr(unify, "WORKFLOW_TOKEN_DDL", ())
                    if older_catalog not in {
                        "catalog_deletions_01",
                        "workflow_catalog_02",
                        "workflow_catalog_03",
                    }:
                        old.setattr(unify, "WORKFLOW_CATALOG_DDL", ())
                    if older_catalog == "queue_priority_01":
                        old.setattr(unify, "RELATIONSHIP_INDEX_DDL", ())
                    if older_catalog in {"queue_priority_01", "relationship_gin_01"}:
                        old.setattr(unify, "ASSET_DDL", ())
                    if older_catalog in {
                        "queue_priority_01",
                        "relationship_gin_01",
                        "managed_assets_01",
                    }:
                        old.setattr(unify, "ASSET_PREFIX_DDL", ())
                    if older_catalog not in {
                        "source_fields_01",
                        "catalog_asset_source_01",
                        "set_activities_01",
                        "catalog_asset_activity_01",
                        "workflow_catalog_02",
                        "workflow_catalog_03",
                        "catalog_deletions_01",
                    }:
                        old.setattr(unify, "SOURCE_FIELDS_DDL", ())
                    if older_catalog not in {
                        "set_activities_01",
                        "catalog_asset_activity_01",
                        "workflow_catalog_02",
                        "workflow_catalog_03",
                        "catalog_deletions_01",
                    }:
                        old.setattr(unify, "SET_ACTIVITIES_DDL", ())
                    if older_catalog not in {
                        "asset_verify_01",
                        "catalog_asset_source_01",
                        "catalog_asset_activity_01",
                        "workflow_catalog_02",
                        "workflow_catalog_03",
                        "catalog_deletions_01",
                    }:
                        old.setattr(unify, "ASSET_VERIFY_DDL", ())
                    first = await run()
                    await run(first["preview_sha256"])
                preview = await run()
                assert preview["from_revision"] == older_catalog
                with pytest.raises(ValueError, match="Preview changed"):
                    await run(first["preview_sha256"])
            second = await asyncpg.connect(
                base.set(database=name).render_as_string(hide_password=False)
            )
            try:
                results = await asyncio.gather(
                    run(preview["preview_sha256"]), run(preview["preview_sha256"], second)
                )
                assert sorted(r["status"] for r in results) == ["already applied", "applied"]
            finally:
                await second.close()
            assert (
                await conn.fetchval("SELECT version_num FROM geomg_alembic_version")
                == unify.REVISION
            )
            assert await conn.fetchval(
                "SELECT to_regclass('public.resources_relationship_arrays_gin') IS NOT NULL"
            )
            assert await conn.fetchval(
                "SELECT bool_and(NOT index_year_derived AND NOT centroid_derived) FROM resources"
            )
            assert await conn.fetchval("SELECT to_regclass('public.asset_versions') IS NOT NULL")
            await conn.execute(
                "SELECT storage_prefix, verification_error FROM asset_uploads LIMIT 0"
            )
            assert tuple(
                await conn.fetchrow(
                    "SELECT status, geographic_scope, content_type, btaa_contributor "
                    "FROM sources WHERE source_id='s'"
                )
            ) == ("active", [], [], None)
            assert tuple(
                await conn.fetchrow(
                    "SELECT code, tags, set_notes FROM sets WHERE set_id = 'managed'"
                )
            ) == ("", [], "")
            assert await conn.fetchval("SELECT to_regclass('public.sets_tags') IS NOT NULL")
            assert await conn.fetchval(
                "SELECT bool_and(edit_token IS NOT NULL) FROM workflow_catalog"
            )
            await conn.execute("UPDATE workflow_catalog SET acquisition_mode = ''")
            for table in ("sources", "sets", "resources"):
                assert (
                    await conn.fetchval(
                        f"SELECT count(*) FROM {table} WHERE deleted_at IS NOT NULL"
                    )
                    == 0
                )
            assert await unify.inventory(conn, ["pilot"]) == before
            assert (await run(preview["preview_sha256"]))["status"] == "already applied"
            assert (
                await conn.fetchval(
                    "SELECT confrelid FROM pg_constraint WHERE conrelid='dependent'::regclass "
                    "AND contype='f'"
                )
                == native
            )
            assert await conn.fetchval("SELECT set_id FROM resources WHERE id='unknown'") is None
            assert (
                await conn.fetchval("SELECT set_id FROM resources WHERE id='existing'") == "managed"
            )
            assert (
                await conn.fetchval("""SELECT t.title FROM resources r JOIN sets s USING(set_id)
                JOIN sources t USING(source_id) WHERE r.id='pilot'""")
                == "Priority 2 Workgroup"
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM lifecycle_activity_entries "
                    "WHERE action='resources.imported'"
                )
                == 3
            )
        finally:
            await conn.close()
    finally:
        await control.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await control.close()


@pytest.mark.asyncio
async def test_disabled_dev2_cannot_start_catalog_adoption(monkeypatch):
    from app.config import get_settings
    from app.resources.unify import main

    monkeypatch.setenv("APP_ENV", "dev2")
    monkeypatch.delenv("GEOMG_V2_ENABLED", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="GEOMG_V2_ENABLED"):
            await main(None)
    finally:
        get_settings.cache_clear()
