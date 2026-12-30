"""Allow attachment jobs and their Activity to refer to standalone Resources."""

UPGRADE = (
    """ALTER TABLE jobs ALTER COLUMN set_id DROP NOT NULL,
       ADD CONSTRAINT job_scope CHECK (set_id IS NOT NULL OR
       (operation = 'assets.attach' AND workflow_id IS NULL AND lifecycle_id IS NULL))""",
    """ALTER TABLE lifecycle_activity_entries ADD CONSTRAINT activity_job_id
       FOREIGN KEY(job_id) REFERENCES jobs(job_id)""",
    """DO $$ DECLARE previous text; BEGIN
        SELECT pg_get_expr(conbin,conrelid) INTO STRICT previous FROM pg_constraint
        WHERE conrelid='lifecycle_activity_entries'::regclass AND conname='activity_subject';
        ALTER TABLE lifecycle_activity_entries DROP CONSTRAINT activity_subject;
        EXECUTE format('ALTER TABLE lifecycle_activity_entries ADD CONSTRAINT activity_subject
            CHECK ((%s) OR (action = ''assets.completed'' AND set_id IS NULL AND source_id IS NULL
            AND lifecycle_id IS NULL AND resource_id IS NULL AND workflow_id IS NULL
            AND workflow_version_id IS NULL AND job_id IS NOT NULL))', previous);
    END $$""",
)
