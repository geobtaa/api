"""Allow staff-defined acquisition modes while retaining the catalog and its references."""

UPGRADE = ("ALTER TABLE workflow_catalog DROP CONSTRAINT workflow_catalog_mode",)
