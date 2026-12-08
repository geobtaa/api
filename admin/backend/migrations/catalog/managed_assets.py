"""Managed asset DDL shared by standalone migrations and in-place catalog adoption."""

# Retain every Activity action allowed by the catalog at its current revision.
UPGRADE = (
    """DO $$ DECLARE previous text; BEGIN
        SELECT pg_get_expr(conbin,conrelid) INTO STRICT previous FROM pg_constraint
        WHERE conrelid='lifecycle_activity_entries'::regclass AND conname='activity_action';
        ALTER TABLE lifecycle_activity_entries DROP CONSTRAINT activity_action;
        EXECUTE format('ALTER TABLE lifecycle_activity_entries ADD CONSTRAINT activity_action
            CHECK ((%s) OR action IN (''asset.updated'',''assets.completed''))', previous);
    END $$""",
    """ALTER TABLE resource_assets ALTER COLUMN file_size TYPE bigint,
       ALTER COLUMN resource_id TYPE text""",
    """ALTER TABLE resource_distributions ALTER COLUMN resource_id TYPE text""",
    """ALTER TABLE job_items ADD COLUMN file_key uuid""",
    """CREATE TABLE asset_managed_resources (resource_id text PRIMARY KEY)""",
    """CREATE TABLE managed_assets (
        asset_id uuid PRIMARY KEY, legacy_id text UNIQUE, friendly_id text,
        set_id text REFERENCES sets(set_id), resource_id text REFERENCES resources(id),
        original_resource_id text, bridge_parent_id text, attachment_id bigint UNIQUE,
            distribution_id bigint,
        title text NOT NULL, label text, reference_type text,
            thumbnail boolean NOT NULL DEFAULT false,
        position integer NOT NULL DEFAULT 0, revision integer NOT NULL DEFAULT 1,
        removed_at timestamptz, purged_at timestamptz,
        removed boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now(),
        CHECK (set_id IS NOT NULL OR resource_id IS NOT NULL OR removed))""",
    """CREATE INDEX managed_assets_resource ON managed_assets(resource_id,position)""",
    """CREATE INDEX managed_assets_inbox ON managed_assets(set_id,created_at,asset_id)""",
    """CREATE TABLE asset_versions (
        version_id uuid PRIMARY KEY, asset_id uuid NOT NULL REFERENCES managed_assets,
        version_number integer NOT NULL DEFAULT 1, UNIQUE(asset_id,version_number),
        filename text NOT NULL, media_type text, byte_count bigint, width integer, height integer,
        derivatives jsonb NOT NULL DEFAULT '{}', checksums jsonb NOT NULL,
            original_url text, object_key text, preview_key text,
        integrity text NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE FUNCTION geomg_immutable_asset_version() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Asset versions are immutable'; END $$""",
    """CREATE TRIGGER immutable_asset_version BEFORE UPDATE OR DELETE ON asset_versions
        FOR EACH ROW EXECUTE FUNCTION geomg_immutable_asset_version()""",
    """CREATE TABLE asset_uploads (
        file_key uuid PRIMARY KEY, set_id text NOT NULL REFERENCES sets(set_id),
        actor_id uuid NOT NULL REFERENCES actors(id), filename text NOT NULL,
            byte_count bigint NOT NULL,
        sha256 text NOT NULL, asset_id uuid REFERENCES managed_assets,
        expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours')""",
    """CREATE TABLE asset_batches (
        batch_id uuid PRIMARY KEY, actor_id uuid NOT NULL REFERENCES actors(id),
        manifest jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE asset_batch_jobs (
        batch_id uuid NOT NULL REFERENCES asset_batches,
            job_id uuid PRIMARY KEY REFERENCES jobs)""",
    """ALTER TABLE jobs DROP CONSTRAINT job_operation""",
    """ALTER TABLE jobs ADD CONSTRAINT job_operation
        CHECK(operation IN ('resources.validate','assets.attach'))""",
    """ALTER TABLE job_items DROP CONSTRAINT job_items_job_id_resource_id_key""",
    """ALTER TABLE job_items DROP CONSTRAINT job_item_disposition""",
    """ALTER TABLE job_items ADD CONSTRAINT job_item_disposition CHECK(disposition IN
        ('pending','unchanged','conflicted','invalid','failed','cancelled','rejected','applied'))""",
    """CREATE UNIQUE INDEX job_validation_resource ON job_items(job_id,resource_id)
        WHERE file_key IS NULL""",
)

ADD_STORAGE_PREFIX = "ALTER TABLE asset_uploads ADD COLUMN storage_prefix text NOT NULL DEFAULT ''"

ADD_VERIFICATION_ERROR = "ALTER TABLE asset_uploads ADD COLUMN verification_error jsonb"
