"""Index catalog relationship arrays for GEOMG lookups."""

from alembic import op

from migrations.catalog.relationship_index import INDEX_NAME, UPGRADE

revision = "relationship_gin_01"
down_revision = "queue_priority_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.drop_index(INDEX_NAME, table_name="resources")
