"""Allow verified files to wait in the uploading staff member's own inbox."""

UPGRADE = (
    "ALTER TABLE asset_uploads ALTER COLUMN set_id DROP NOT NULL",
    """ALTER TABLE managed_assets ADD COLUMN inbox_owner_id uuid REFERENCES actors(id),
       DROP CONSTRAINT managed_assets_check,
       ADD CONSTRAINT managed_assets_destination CHECK (
           (set_id IS NULL AND resource_id IS NULL AND NOT removed)
           = (inbox_owner_id IS NOT NULL))""",
    """DO $$ DECLARE previous text; BEGIN
        SELECT pg_get_expr(conbin,conrelid) INTO STRICT previous FROM pg_constraint
        WHERE conrelid='lifecycle_activity_entries'::regclass AND conname='activity_subject';
        ALTER TABLE lifecycle_activity_entries DROP CONSTRAINT activity_subject;
        EXECUTE format('ALTER TABLE lifecycle_activity_entries ADD CONSTRAINT activity_subject
            CHECK ((%s) OR (action = ''asset.updated'' AND set_id IS NULL AND source_id IS NULL
            AND lifecycle_id IS NULL AND resource_id IS NULL AND workflow_id IS NULL
            AND workflow_version_id IS NULL AND job_id IS NULL AND details ? ''asset_id''))',
            previous);
    END $$""",
)
