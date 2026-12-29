"""Profile v2 associations."""

from alembic import op

from migrations.catalog.profile import UPGRADE, guard

revision = "resource_profile_01"
down_revision = "resource_code_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (
        SELECT FROM resources WHERE standalone_source_id IS NOT NULL
    ) THEN RAISE EXCEPTION 'Cannot discard independent Source assignments'; END IF; END $$""")
    op.drop_column("resource_bulk_items", "warnings")
    op.drop_column("resources", "standalone_source_id")
    op.execute(guard(True))
