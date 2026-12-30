"""Give Set notes a Set-specific name."""

from alembic import op

from migrations.catalog.set_notes import UPGRADE

revision = "set_notes_01"
down_revision = "resource_derivations_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.alter_column("sets", "set_notes", new_column_name="admin_notes")
