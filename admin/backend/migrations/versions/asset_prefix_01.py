"""Keep each upload in its original object-key namespace through retries and expiration."""

from alembic import op

from migrations.catalog.managed_assets import ADD_STORAGE_PREFIX

revision = "asset_prefix_01"
down_revision = "managed_assets_01"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(ADD_STORAGE_PREFIX)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM asset_uploads WHERE storage_prefix <> '')
        THEN RAISE EXCEPTION 'Cannot discard storage prefixes for existing reservations';
        END IF; END $$""")
    op.drop_column("asset_uploads", "storage_prefix")
