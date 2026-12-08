"""Give each Workflow catalog entry an optimistic concurrency token."""

from alembic import op

from migrations.catalog.workflow_catalog import ADD_EDIT_TOKEN

revision = "workflow_catalog_03"
down_revision = "workflow_catalog_02"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(ADD_EDIT_TOKEN)


def downgrade():
    op.drop_column("workflow_catalog", "edit_token")
