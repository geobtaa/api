from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator

from app.auth import SESSION_READ_PERMISSION
from app.identity.schemas import Grants

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    ),
]


# One role for routine catalog work: every tester can do whatever staff do day to day.
# Account management, password resets, Source/Set deletion and the workflow catalog stay
# with administrators. Sessions recompute this set, so changes apply to existing testers.
CATALOG_EDITOR_PERMISSIONS = frozenset(
    {
        SESSION_READ_PERMISSION,
        "assets:manage",
        "resources:read",
        "resources:create",
        "resources:update",
        "resources:edit-published",
        "resources:intake-manage",
        "resources:associate",
        "resources:import",
        "resources:bulk-update",
        "resources:delete",
        "sets:read",
        "sets:create",
        "sets:update",
        "sets:retired-read",
        "sets:retire",
        "sets:restore",
        "set-activity:read",
        "sources:read",
        "sources:use",
        "sources:create",
        "sources:update",
        "source-activity:read",
        "source-activity:create",
        "workflows:read",
        "workflows:change",
        "workflows:activate",
    }
)


class LocalAccount(Grants):
    email: Email


class LocalEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email


class PasswordLogin(LocalEmail):
    password: SecretStr = Field(min_length=15, max_length=256)
    setup_code: SecretStr | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("password")
    @classmethod
    def nonblank(cls, value):
        if not value.get_secret_value().strip():
            raise ValueError("Enter a password")
        return value


class SetupResponse(BaseModel):
    actor_id: UUID
    expires_at: datetime
    setup_code: str | None
