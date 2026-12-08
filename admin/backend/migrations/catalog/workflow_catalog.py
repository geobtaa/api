"""Allow staff-defined acquisition modes while retaining the catalog and its references."""

UPGRADE = ("ALTER TABLE workflow_catalog DROP CONSTRAINT workflow_catalog_mode",)

ADD_EDIT_TOKEN = (
    "ALTER TABLE workflow_catalog ADD COLUMN edit_token UUID NOT NULL DEFAULT gen_random_uuid()"
)
