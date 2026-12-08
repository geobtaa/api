"""Expand the independent Source catalog and retain existing identities and codes."""

from alembic import op

from migrations.catalog.source_fields import UPGRADE

revision = "source_fields_01"
down_revision = "asset_prefix_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM sources WHERE code IS NOT NULL OR organization IS NOT NULL
            OR btaa_contributor IS NOT NULL OR platform IS NOT NULL OR status <> 'active'
            OR cardinality(content_type) > 0 OR cardinality(geographic_scope) > 0)
        THEN RAISE EXCEPTION 'Cannot discard populated Source catalog fields'; END IF;
        END $$""")
    op.execute("""ALTER TABLE sources
        DROP COLUMN geographic_scope, DROP COLUMN content_type, DROP COLUMN btaa_contributor,
        DROP COLUMN status, DROP COLUMN platform, DROP COLUMN organization, DROP COLUMN code""")
