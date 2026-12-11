"""Set metadata DDL shared by Alembic and catalog adoption."""

UPGRADE = (
    """ALTER TABLE sets ADD COLUMN code varchar(128) NOT NULL DEFAULT ''
        CONSTRAINT set_code_bound CHECK (length(code) <= 128)""",
    r"""DO $$ BEGIN
        IF EXISTS (SELECT FROM sets WHERE description <> '' AND
            length(admin_notes) + CASE WHEN admin_notes = '' THEN 0 ELSE 2 END
            + length(E'Former description:\n') + length(description) > 10000)
        THEN RAISE EXCEPTION 'Former description exceeds the 10000-character admin_notes limit';
        END IF;
    END $$""",
    r"""UPDATE sets SET admin_notes = concat_ws(E'\n\n', nullif(admin_notes, ''),
        E'Former description:\n' || description) WHERE description <> ''""",
    """ALTER TABLE sets DROP COLUMN description, DROP CONSTRAINT set_tags_bound""",
    """ALTER TABLE sets ADD COLUMN normalized_tags text[] NOT NULL DEFAULT '{}'""",
    """UPDATE sets SET normalized_tags = ARRAY(
        SELECT tag FROM (
            SELECT regexp_replace(value, '^[[:space:]]+|[[:space:]]+$', '', 'g') AS tag, ord
            FROM unnest(string_to_array(tags, '|')) WITH ORDINALITY AS t(value, ord)
        ) parsed WHERE tag <> '' GROUP BY tag ORDER BY min(ord)
    ) WHERE tags <> ''""",
    """ALTER TABLE sets DROP COLUMN tags""",
    """ALTER TABLE sets RENAME COLUMN normalized_tags TO tags""",
    """ALTER TABLE sets ADD CONSTRAINT set_tags_bound
        CHECK (cardinality(tags) <= 50 AND tags = (tags::varchar(128)[])::text[])""",
    """CREATE INDEX sets_tags ON sets USING gin(tags)""",
)
