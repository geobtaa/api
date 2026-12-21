from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

SourceID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
Title = Annotated[str, Field(min_length=1, max_length=250)]


class LegacySourceFields(BaseModel):
    """Fields available to the historical 0022 ownership manifest."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Title
    description: str = Field(default="", max_length=5000)
    landing_page: str | None = Field(
        default=None,
        max_length=2048,
        description="Public homepage or browse URL, not an acquisition endpoint or credential.",
    )
    admin_notes: str = Field(default="", max_length=10000, description="Staff-only notes")
    legacy_code: str | None = Field(
        default=None, max_length=128, description="Non-unique original code; not Source identity"
    )

    @field_validator("landing_page")
    @classmethod
    def safe_link(cls, value):
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "\\" in value
            or any(c.isspace() or ord(c) < 32 for c in value)
        ):
            raise ValueError("Use an HTTP(S) public URL without embedded credentials")
        _ = parsed.port
        return value


SourceStatus = Literal["active", "retired"]
Contributor = Literal[
    "BTAA-GIN",
    "Indiana University",
    "Michigan State University",
    "Northwestern University",
    "The Ohio State University",
    "Pennsylvania State University",
    "Purdue University",
    "Rutgers University",
    "University of Chicago",
    "University of Illinois",
    "University of Iowa",
    "University of Maryland",
    "University of Michigan",
    "University of Minnesota",
    "University of Nebraska-Lincoln",
    "University of Oregon",
    "University of Washington",
    "University of Wisconsin-Madison",
    "University of Southern California",
]
CatalogTerm = Annotated[str, Field(min_length=1, pattern=r"^[^\r\n]+$")]


class SourceFields(LegacySourceFields):
    code: str | None = None
    organization: str | None = None
    btaa_contributor: Contributor | None = None
    platform: str | None = None
    status: SourceStatus = "active"
    content_type: list[CatalogTerm] = Field(default_factory=list)
    geographic_scope: list[CatalogTerm] = Field(default_factory=list)


class SourceCreate(SourceFields):
    """Create an independent Source with a system-generated ID."""


class InventorySourceCreate(SourceCreate):
    """Retain an existing inventory identity during catalog import."""

    source_id: SourceID


class SourceUpdate(SourceFields):
    title: Title | None = None
    lock_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def editable_fields(self):
        changed = self.model_fields_set - {"lock_version"}
        if not changed:
            raise ValueError("Supply at least one editable field")
        if "title" in changed and self.title is None:
            raise ValueError("Title cannot be cleared")
        return self


class SourceResponse(SourceFields):
    source_id: str
    lock_version: int
    created_at: datetime
    updated_at: datetime


class SourcePage(BaseModel):
    items: list[SourceResponse]
    total: int
    offset: int
    limit: int


class SourceEditorContract(BaseModel):
    can_publish: bool = False
    can_delete: bool = False
    create: bool
    update: bool
    activity_read: bool
    resource_read: bool
    set_read: bool
    fields: dict[str, dict[str, Any]]


ActivityOutcome = Literal["succeeded", "partially_succeeded", "failed", "cancelled", "rejected"]


class SourceActivityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["review.completed", "harvest.completed"]
    outcome: ActivityOutcome
    reason: str = Field(
        min_length=1, max_length=1000, description="Staff account of work and outcome"
    )
    occurred_at: AwareDatetime | None = Field(
        default=None,
        description="When work occurred, with timezone; omit for server time. No future dates.",
    )

    @field_validator("occurred_at")
    @classmethod
    def utc_time(cls, value):
        return value.astimezone(UTC) if value is not None else None


class SourceActivityResponse(BaseModel):
    id: UUID
    source_id: str
    actor_id: UUID
    actor_display_name: str
    action: Literal["source.created", "source.updated", "review.completed", "harvest.completed"]
    outcome: ActivityOutcome
    occurred_at: datetime
    recorded_at: datetime
    origin: str
    correlation_id: UUID
    reason: str | None
    details: dict


class SourceActivityPage(BaseModel):
    items: list[SourceActivityResponse]
    total: int
    offset: int
    limit: int
