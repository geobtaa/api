"""Release-scoped Overture reference data and reproducible resource classifications."""

from sqlalchemy import create_engine, text

from db.config import DATABASE_URL

STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS postgis",
    """CREATE TABLE IF NOT EXISTS overture_releases (
        release TEXT PRIMARY KEY, schema_info JSONB NOT NULL DEFAULT '{}',
        status TEXT NOT NULL CHECK (status IN ('staging', 'ready')),
        attribution TEXT NOT NULL DEFAULT '© OpenStreetMap contributors, Overture Maps Foundation',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    """ALTER TABLE overture_releases ADD COLUMN IF NOT EXISTS
        license TEXT NOT NULL DEFAULT 'ODbL-1.0'""",
    """CREATE TABLE IF NOT EXISTS gazetteer_overture_divisions (
        release TEXT REFERENCES overture_releases(release), id TEXT NOT NULL,
        name TEXT NOT NULL, subtype TEXT NOT NULL, country TEXT NOT NULL, region TEXT,
        parent_id TEXT, state_id TEXT, hierarchies JSONB NOT NULL,
        version INTEGER NOT NULL, sources JSONB NOT NULL,
        PRIMARY KEY (release, id))""",
    """CREATE TABLE IF NOT EXISTS gazetteer_overture_areas (
        release TEXT NOT NULL, id TEXT NOT NULL, division_id TEXT NOT NULL,
        version INTEGER NOT NULL, sources JSONB NOT NULL,
        geometry geometry(MultiPolygon,4326) NOT NULL,
        PRIMARY KEY (release,id),
        FOREIGN KEY (release,division_id) REFERENCES gazetteer_overture_divisions(release,id))""",
    """CREATE TABLE IF NOT EXISTS gazetteer_overture_land (
        release TEXT NOT NULL, division_id TEXT NOT NULL,
        geometry geometry(MultiPolygon,4326) NOT NULL, ambiguous BOOLEAN NOT NULL DEFAULT false,
        PRIMARY KEY (release,division_id),
        FOREIGN KEY (release,division_id) REFERENCES gazetteer_overture_divisions(release,id))""",
    """CREATE TABLE IF NOT EXISTS resource_extent (
        resource_id TEXT REFERENCES resources(id) ON DELETE CASCADE,
        release TEXT REFERENCES overture_releases(release), classifier_version TEXT NOT NULL,
        fingerprint TEXT NOT NULL, result JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (resource_id,release,classifier_version))""",
    """CREATE INDEX IF NOT EXISTS overture_areas_geometry_idx
        ON gazetteer_overture_areas USING gist(geometry)""",
    """CREATE INDEX IF NOT EXISTS overture_land_geometry_idx
        ON gazetteer_overture_land USING gist(geometry)""",
    """CREATE INDEX IF NOT EXISTS overture_divisions_type_idx
        ON gazetteer_overture_divisions(release,subtype,country)""",
]


def install_overture_extent():
    engine = create_engine(DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        with engine.begin() as connection:
            for statement in STATEMENTS:
                connection.execute(text(statement))
    finally:
        engine.dispose()
