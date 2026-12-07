"""Index pending GEOMG requests by staff priority and due time."""

from alembic import op

from migrations.catalog.queue_priority import UPGRADE

revision = "queue_priority_01"
down_revision = "unify_catalog_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("DROP TRIGGER geomg_sync_bridge_priority ON public.alpha_bridge_state")
    op.execute("DROP FUNCTION public.geomg_sync_bridge_priority()")
    op.execute("DROP TRIGGER geomg_set_request_priority ON public.resource_projection_requests")
    op.execute("DROP FUNCTION public.geomg_set_request_priority()")
    op.drop_column("resource_projection_requests", "staff_edit")
