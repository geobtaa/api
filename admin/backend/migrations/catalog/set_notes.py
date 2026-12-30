"""Rename only Set notes, retaining the text, default and length constraint."""

UPGRADE = ("ALTER TABLE sets RENAME COLUMN admin_notes TO set_notes",)
