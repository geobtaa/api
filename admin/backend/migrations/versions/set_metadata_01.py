"""Finalize Set metadata while preserving legacy codes and operational state."""

from alembic import op

from migrations.catalog.set_metadata import UPGRADE

revision = "set_metadata_01"
down_revision = "catalog_deletions_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("DROP INDEX sets_tags")
    op.execute("ALTER TABLE sets DROP CONSTRAINT set_tags_bound, ALTER COLUMN tags DROP DEFAULT")
    op.execute("ALTER TABLE sets ALTER COLUMN tags TYPE text USING array_to_string(tags, '|')")
    op.execute("""ALTER TABLE sets ALTER COLUMN tags SET DEFAULT '',
        ADD CONSTRAINT set_tags_bound CHECK (length(tags) <= 2000),
        DROP COLUMN code,
        ADD COLUMN description text NOT NULL DEFAULT ''
        CONSTRAINT set_description_bound CHECK (length(description) <= 5000)""")
