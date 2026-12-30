"""Unknown historical values must be treated as manual overrides."""

UPGRADE = (
    """ALTER TABLE resources
       ADD COLUMN index_year_derived boolean NOT NULL DEFAULT false,
       ADD COLUMN centroid_derived boolean NOT NULL DEFAULT false""",
)
