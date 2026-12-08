"""Allow optional free-text acquisition modes in the Workflow catalog."""

from alembic import op

from migrations.catalog.workflow_catalog import UPGRADE

revision = "workflow_catalog_02"
down_revision = "catalog_asset_activity_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    # PostgreSQL refuses this downgrade if an entry uses a newly supported mode.
    op.create_check_constraint(
        "workflow_catalog_mode",
        "workflow_catalog",
        "acquisition_mode IN ('automated_retrieval', 'mediated_deposit', 'manual_curation')",
    )
