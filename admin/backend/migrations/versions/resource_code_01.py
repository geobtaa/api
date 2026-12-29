"""Populate previously evidence-only Resource codes."""

from alembic import op

from migrations.catalog.resource_code import UPGRADE

revision = "resource_code_01"
down_revision = "set_metadata_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    # The column predates this revision. Keep codes and any subsequent staff edits.
    pass
