"""Allow staff uploads without a managing Set."""

from alembic import op

from migrations.catalog.asset_inbox import UPGRADE
from migrations.versions.resource_create_01 import CREATE_SUBJECT, PREVIOUS_SUBJECTS

revision = "asset_inbox_01"
down_revision = "set_notes_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    # Restoring these checks refuses to discard standalone uploads or their history.
    op.alter_column("asset_uploads", "set_id", nullable=False)
    op.drop_constraint("activity_subject", "lifecycle_activity_entries", type_="check")
    op.create_check_constraint(
        "activity_subject",
        "lifecycle_activity_entries",
        f"CASE WHEN action = 'resource.created' THEN ({CREATE_SUBJECT}) "
        f"ELSE ({PREVIOUS_SUBJECTS}) END",
    )
    op.execute("""ALTER TABLE managed_assets DROP CONSTRAINT managed_assets_destination,
        ADD CONSTRAINT managed_assets_check CHECK
        (set_id IS NOT NULL OR resource_id IS NOT NULL OR removed),
        DROP COLUMN inbox_owner_id""")
