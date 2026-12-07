"""Index pending GEOMG requests by staff priority and due time."""

from alembic import op

from migrations.catalog.queue_priority import UPGRADE

revision = "queue_priority_01"
down_revision = "unify_catalog_01"
branch_labels = None
depends_on = None


def upgrade():
    # Standalone GEOMG and its isolated integration schemas use Alembic's
    # current schema. The shared-catalog installer explicitly targets public.
    bind = op.get_bind()
    schema = bind.dialect.identifier_preparer.quote_schema(
        bind.exec_driver_sql("SELECT current_schema()").scalar_one()
    )
    for statement in UPGRADE:
        op.execute(statement.replace("public.", schema + "."))


def downgrade():
    op.execute("DROP TRIGGER geomg_sync_bridge_priority ON alpha_bridge_state")
    op.execute("DROP FUNCTION geomg_sync_bridge_priority()")
    op.execute("DROP TRIGGER geomg_set_request_priority ON resource_projection_requests")
    op.execute("DROP FUNCTION geomg_set_request_priority()")
    op.drop_column("resource_projection_requests", "staff_edit")
