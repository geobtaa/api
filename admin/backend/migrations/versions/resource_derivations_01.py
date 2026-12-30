"""Track ownership of calculated years and centroids."""

from alembic import op

from migrations.catalog.derivations import UPGRADE

revision = "resource_derivations_01"
down_revision = "resource_profile_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.drop_column("resources", "centroid_derived")
    op.drop_column("resources", "index_year_derived")
