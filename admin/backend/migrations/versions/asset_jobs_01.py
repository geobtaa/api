"""Keep standalone manifest jobs and their Activity without an artificial Set."""

from alembic import op

from migrations.catalog.asset_jobs import UPGRADE
from migrations.versions.resource_create_01 import CREATE_SUBJECT, PREVIOUS_SUBJECTS

revision = "asset_jobs_01"
down_revision = "asset_inbox_01"
branch_labels = None
depends_on = None


def upgrade():
    for statement in UPGRADE:
        op.execute(statement)


def downgrade():
    # Reject a downgrade that would discard standalone jobs or their history.
    op.alter_column("jobs", "set_id", nullable=False)
    op.drop_constraint("job_scope", "jobs", type_="check")
    table = "lifecycle_activity_entries"
    op.drop_constraint("activity_job_id", table, type_="foreignkey")
    op.drop_constraint("activity_subject", table, type_="check")
    op.create_check_constraint(
        "activity_subject",
        table,
        f"(CASE WHEN action = 'resource.created' THEN ({CREATE_SUBJECT}) "
        f"ELSE ({PREVIOUS_SUBJECTS}) END) OR (action = 'asset.updated' AND set_id IS NULL "
        "AND source_id IS NULL AND lifecycle_id IS NULL AND resource_id IS NULL "
        "AND workflow_id IS NULL AND workflow_version_id IS NULL AND job_id IS NULL "
        "AND details ? 'asset_id')",
    )
