"""Manual curation history, shared by Alembic and shared-catalog adoption."""

UPGRADE = (
    """CREATE TABLE set_activities (
        activity_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        set_id varchar(128) NOT NULL REFERENCES sets(set_id),
        date date NOT NULL,
        activity_type text NOT NULL CHECK (activity_type IN
            ('harvest','acquisition','ingest','review','enrich','update','retire','other')),
        notes text,
        new_records integer CHECK (new_records >= 0),
        retired_records integer CHECK (retired_records >= 0),
        lock_version integer NOT NULL DEFAULT 1 CHECK (lock_version > 0),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX set_activities_date ON set_activities (date, activity_id)",
    "CREATE INDEX set_activities_set_date ON set_activities (set_id, date, activity_id)",
)
