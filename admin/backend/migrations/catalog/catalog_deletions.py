"""Retain catalog identities, ownership links and metadata after deletion."""

TABLES = ("sources", "sets", "resources")
UPGRADE = tuple(f"ALTER TABLE {table} ADD COLUMN deleted_at timestamptz" for table in TABLES)
