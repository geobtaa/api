"""Staff-maintained Set Activity Log."""

from alembic import op

from migrations.catalog.set_activities import UPGRADE

revision = "set_activities_01"
down_revision = "source_fields_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM set_activities)
        THEN RAISE EXCEPTION 'Cannot discard Set activities'; END IF; END $$""")
    op.drop_table("set_activities")
