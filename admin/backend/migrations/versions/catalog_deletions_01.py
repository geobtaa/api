"""Timestamp soft deletion of Sources, Sets and Resources."""

from alembic import op

from migrations.catalog.catalog_deletions import TABLES, UPGRADE

revision = "catalog_deletions_01"
down_revision = "workflow_catalog_03"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    for table in TABLES:
        op.execute(f"""DO $$ BEGIN
            IF EXISTS (SELECT FROM {table} WHERE deleted_at IS NOT NULL)
            THEN RAISE EXCEPTION 'Cannot discard catalog deletion timestamps'; END IF;
            END $$""")
        op.drop_column(table, "deleted_at")
