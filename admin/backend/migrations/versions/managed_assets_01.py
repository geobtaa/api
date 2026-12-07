"""GEOMG-owned inventory, immutable file records and manifest row receipts."""

from alembic import op

from migrations.catalog.managed_assets import UPGRADE

revision = "managed_assets_01"
down_revision = "relationship_gin_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM managed_assets)
        OR EXISTS(SELECT FROM asset_batches)
        OR EXISTS(SELECT FROM asset_uploads) THEN RAISE EXCEPTION 'Cannot discard asset history';
        END IF; END $$""")
    previous = (
        op.get_bind()
        .exec_driver_sql("""
        SELECT pg_get_expr(conbin,conrelid) FROM pg_constraint
        WHERE conrelid='lifecycle_activity_entries'::regclass AND conname='activity_action'""")
        .scalar_one()
    )
    op.drop_constraint("activity_action", "lifecycle_activity_entries")
    op.create_check_constraint(
        "activity_action",
        "lifecycle_activity_entries",
        "(" + previous + ") AND action NOT IN ('asset.updated','assets.completed')",
    )
    op.execute("DROP INDEX job_validation_resource")
    op.drop_column("job_items", "file_key")
    op.execute("ALTER TABLE job_items ADD UNIQUE(job_id,resource_id)")
    op.execute("ALTER TABLE job_items DROP CONSTRAINT job_item_disposition")
    op.execute("""ALTER TABLE job_items ADD CONSTRAINT job_item_disposition CHECK(disposition IN
        ('pending','unchanged','conflicted','invalid','failed','cancelled','rejected'))""")
    op.execute("ALTER TABLE jobs DROP CONSTRAINT job_operation")
    op.execute(
        "ALTER TABLE jobs ADD CONSTRAINT job_operation CHECK(operation='resources.validate')"
    )
    for table in (
        "asset_batch_jobs",
        "asset_batches",
        "asset_uploads",
        "asset_versions",
        "managed_assets",
        "asset_managed_resources",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION geomg_immutable_asset_version()")
