"""Source catalog columns shared by Alembic and in-place catalog adoption."""

UPGRADE = (
    """ALTER TABLE sources
        ADD COLUMN code text,
        ADD COLUMN organization text,
        ADD COLUMN platform text,
        ADD COLUMN status varchar(7) NOT NULL DEFAULT 'active'
            CONSTRAINT source_status CHECK (status IN ('active', 'retired')),
        ADD COLUMN btaa_contributor varchar(64) CONSTRAINT source_btaa_contributor CHECK (
            btaa_contributor IN (
                'BTAA-GIN', 'Indiana University', 'Michigan State University',
                'Northwestern University', 'The Ohio State University',
                'Pennsylvania State University',
                'Purdue University', 'Rutgers University', 'University of Chicago',
                'University of Illinois',
                'University of Iowa', 'University of Maryland', 'University of Michigan',
                'University of Minnesota', 'University of Nebraska-Lincoln', 'University of Oregon',
                'University of Washington', 'University of Wisconsin-Madison',
                'University of Southern California'
            )),
        ADD COLUMN content_type text[] NOT NULL DEFAULT '{}',
        ADD COLUMN geographic_scope text[] NOT NULL DEFAULT '{}'""",
)
