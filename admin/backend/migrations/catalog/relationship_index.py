"""Shared index definition for Alembic upgrades and in-place catalog adoption."""

INDEX_NAME = "resources_relationship_arrays_gin"
USING_GIN = (
    'USING gin (dct_relation_sm, "dct_isPartOf_sm", "pcdm_memberOf_sm", '
    'dct_source_sm, "dct_isVersionOf_sm", dct_replaces_sm, "dct_isReplacedBy_sm")'
)

# A populated catalog may already have the index from an online build.
# IF NOT EXISTS alone would silently accept an invalid or differently defined index.
UPGRADE = (
    f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON resources {USING_GIN}",
    f"""DO $$ BEGIN
        IF NOT EXISTS (
            SELECT FROM pg_index i JOIN pg_class t ON t.oid = i.indrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE i.indrelid = 'resources'::regclass AND i.indexrelid = '{INDEX_NAME}'::regclass
              AND i.indisvalid AND i.indisready
              AND pg_get_indexdef(i.indexrelid) = format(
                  'CREATE INDEX {INDEX_NAME} ON %I.%I {USING_GIN}', n.nspname, t.relname)
        ) THEN
            RAISE EXCEPTION 'Invalid or unexpected index definition for {INDEX_NAME}';
        END IF;
    END $$""",
)
