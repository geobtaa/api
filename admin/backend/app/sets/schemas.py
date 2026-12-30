"""Set catalog contracts; configuration labels do not authorize execution."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.catalog_ids import generate_catalog_id
from app.sources.schemas import LegacySourceFields, SourceID, Title
from app.workflows.catalog import WorkflowCatalogEntry

SetID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
SetStatus = Literal["active", "inactive", "retired"]


class _SharedSetFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: Title
    set_scope: str = Field(default="", max_length=5000)
    endpoint_url: str | None = Field(
        default=None,
        max_length=2048,
        description="HTTP(S) endpoint without embedded credentials; never fetched by this editor",
    )
    endpoint_description: str = Field(default="", max_length=1000)
    workflow_catalog_id: str | None = Field(
        default=None, max_length=128, description="Shared descriptive workflow catalog ID"
    )
    review_interval: str = Field(
        default="", max_length=64, description="Descriptive interval; does not establish a schedule"
    )
    harvest_interval: str = Field(
        default="", max_length=64, description="Descriptive interval; does not establish a schedule"
    )

    @field_validator("endpoint_url")
    @classmethod
    def safe_endpoint(cls, value):
        return LegacySourceFields.safe_link(value)


class LegacySetFields(_SharedSetFields):
    """Fields available to historical ownership manifests and command receipts."""

    admin_notes: str = Field(default="", max_length=10000)
    legacy_code: str = Field(default="", max_length=128)
    description: str = Field(default="", max_length=5000)
    workflow: str = Field(default="", max_length=128)
    tags: str = Field(default="", max_length=2000)


class LegacySetCreate(LegacySetFields):
    source_id: SourceID
    set_id: SetID = Field(default_factory=generate_catalog_id)
    status: Literal["active", "inactive"] = "active"


class LegacySetUpdate(LegacySetFields):
    title: Title | None = None
    lock_version: int = Field(ge=1, strict=True)


class SetFields(_SharedSetFields):
    set_notes: str = Field(default="", max_length=10000, description="Staff-only notes")
    code: str = Field(default="", max_length=128, pattern=r"^[^\x00]*$")
    tags: list[Annotated[str, Field(max_length=128, pattern=r"^[^\x00]*$")]] = Field(
        default_factory=list,
        max_length=50,
        description="Ordered tags. Whitespace is trimmed and empty or repeated tags are removed.",
    )

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, values):
        if isinstance(values, list) and all(isinstance(tag, str) for tag in values):
            return list(dict.fromkeys(value for tag in values if (value := tag.strip())))
        return values


class SetCreate(SetFields):
    legacy_code: str = Field(default="", max_length=128, description="Imported legacy code")
    status: Literal["active"] = Field(default="active")
    set_id: SetID = Field(
        default_factory=generate_catalog_id,
        description="Immutable case-sensitive ID. Omit to generate a 12-character NanoID.",
    )
    source_id: SourceID = Field(description="Required existing Source")


class SetUpdate(SetFields):
    source_id: SourceID | None = None
    title: Title | None = None
    lock_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def editable_fields(self):
        changed = self.model_fields_set - {"lock_version"}
        if not changed:
            raise ValueError("Supply at least one editable field")
        if "source_id" in changed and self.source_id is None:
            raise ValueError("Source cannot be cleared")
        if "title" in changed and self.title is None:
            raise ValueError("Title cannot be cleared")
        return self


# Replay bodies from after Set metadata changed but before the notes rename.
class PreRenameSetCreate(SetCreate):
    set_notes: str = Field(alias="admin_notes", max_length=10000)


class PreRenameSetUpdate(SetUpdate):
    set_notes: str = Field(alias="admin_notes", max_length=10000)


class SetResponse(SetFields):
    # Historical receipts may contain tags that predate the catalog's write limits.
    tags: list[str]
    source_title: str
    workflow: str = Field(description="Historical free-text workflow label")
    legacy_code: str
    last_activity: date | None = Field(description="Latest date in the Set Activity Log")
    last_reviewed: date | None = Field(description="Latest review date in the Set Activity Log")
    last_harvested: date | None = Field(description="Latest harvest date in the Set Activity Log")
    source_deleted: bool = False
    workflow_entry: WorkflowCatalogEntry | None = None
    represented_by_id: str | None = None
    resource_count: int = 0
    status: SetStatus
    set_id: str
    source_id: str
    lock_version: int
    created_at: datetime
    updated_at: datetime


class SetBrowse(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    q: str = Field(default="", max_length=200)
    offset: int = Field(default=0, ge=0, le=1000000)
    limit: int = Field(default=100, ge=1, le=500)
    source_id: SetID | None = None
    status: SetStatus | Literal["all"] | None = None
    tag: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[^\x00]*$")
    sort: Literal[
        "title", "code", "status", "updated_at", "last_activity", "last_reviewed", "last_harvested"
    ] = "title"
    direction: Literal["asc", "desc"] = "asc"
    last_activity_from: date | None = None
    last_activity_to: date | None = None
    last_reviewed_from: date | None = None
    last_reviewed_to: date | None = None
    last_harvested_from: date | None = None
    last_harvested_to: date | None = None


class SetPage(BaseModel):
    items: list[SetResponse]
    total: int
    offset: int
    limit: int


class SetStateAction(BaseModel):
    current: SetStatus
    target: SetStatus
    label: str


class OptionalNote(BaseModel):
    """Routine changes need no reason or confirmation. Older clients may still send both."""

    reason: str | None = Field(
        default=None, max_length=1000, description="Optional note kept in Activity"
    )
    confirmed: bool | None = Field(default=None, description="Ignored; kept for older clients")

    @field_validator("reason")
    @classmethod
    def optional_reason(cls, value):
        return (value or "").strip() or None


class SetStateChange(OptionalNote):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    target: SetStatus
    lock_version: int = Field(ge=1, strict=True)


class SetStatePreview(BaseModel):
    set_id: str
    title: str
    current: SetStatus
    target: SetStatus
    lock_version: int
    open_tasks: int
    active_jobs: int
    managed_resources: int
    can_proceed: bool
    consequences: list[str]


class SetEditorContract(BaseModel):
    change_source: bool = False
    can_publish: bool = False
    can_delete: bool = False
    create: bool
    update: bool
    activity_read: bool
    activity_types: list[str]
    workflow_read: bool
    representative_update: bool
    fields: dict[str, dict[str, Any]]
    states: list[SetStatus]
    state_actions: list[SetStateAction]


class SetActivityResponse(BaseModel):
    id: UUID
    set_id: str
    actor_id: UUID
    actor_display_name: str
    action: str
    outcome: Literal["succeeded", "partially_succeeded", "failed", "cancelled", "rejected"]
    resource_id: str | None = None
    workflow_id: UUID | None = None
    workflow_version_id: UUID | None = None
    job_id: UUID | None = None
    occurred_at: datetime
    recorded_at: datetime
    reason: str | None
    details: dict


class SetActivityPage(BaseModel):
    items: list[SetActivityResponse]
    total: int
    offset: int
    limit: int
