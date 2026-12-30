"""Allow reparenting Sets and independent Resource ownership."""


def guard(fixed):
    parent = "OR NEW.source_id IS DISTINCT FROM OLD.source_id" if fixed else ""
    return f"""CREATE OR REPLACE FUNCTION set_identity_guard() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
    IF NEW.set_id IS DISTINCT FROM OLD.set_id {parent}
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.created_by_actor_id IS DISTINCT FROM OLD.created_by_actor_id THEN
        RAISE EXCEPTION 'Set identity and creation attribution are immutable';
    END IF;
    RETURN NEW;
    END $$"""


UPGRADE = (
    guard(False),
    "ALTER TABLE resource_bulk_items ADD COLUMN warnings jsonb NOT NULL DEFAULT '[]'",
    """ALTER TABLE resources ADD COLUMN standalone_source_id varchar(128)
    REFERENCES sources(source_id) CHECK (set_id IS NULL OR standalone_source_id IS NULL)""",
    "CREATE INDEX resources_standalone_source ON resources(standalone_source_id) "
    "WHERE standalone_source_id IS NOT NULL",
)
