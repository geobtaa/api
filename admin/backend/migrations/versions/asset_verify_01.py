"""Retain the outcome of background inspection for authenticated upload polling."""

from alembic import op

from migrations.catalog.managed_assets import ADD_VERIFICATION_ERROR

revision = "asset_verify_01"
down_revision = "asset_prefix_01"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(ADD_VERIFICATION_ERROR)


def downgrade():
    op.drop_column("asset_uploads", "verification_error")
