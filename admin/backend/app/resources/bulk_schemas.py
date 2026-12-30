import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.resources.editor import LABELS


class BulkEdit(BaseModel):
    """Choose one operation per field. Lists use exact, case-sensitive matches."""

    model_config = ConfigDict(extra="forbid")
    selection_id: UUID
    values: dict[str, Any] = Field(default_factory=dict, max_length=100)
    append_values: dict[str, list[Any]] = Field(
        default_factory=dict, max_length=100, description="Append missing list values in order."
    )
    remove_values: dict[str, list[Any]] = Field(
        default_factory=dict, max_length=100, description="Remove all exact matches from each list."
    )
    clear_fields: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def valid_payload(self):
        data = json.dumps(self.model_dump(mode="json"), allow_nan=False)
        if len(data.encode()) > 1_000_000:
            raise ValueError("Edit requests must be at most 1 MB")
        if any("\x00" in value for value in self.clear_fields):
            raise ValueError("Fields cannot contain null characters")
        for value in (
            *self.values.values(),
            *self.append_values.values(),
            *self.remove_values.values(),
        ):
            entries = value if isinstance(value, list) else [value]
            if any(isinstance(v, str) and "\x00" in v for v in entries):
                raise ValueError("Metadata cannot contain null characters")
        return self


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]


class BulkId(BaseModel):
    id: UUID


class BulkSummary(BulkId):
    selection_id: UUID
    reverts: UUID | None
    actor_name: str
    created_at: datetime
    applied_at: datetime | None
    applied_by: str | None
    fields: list[str]

    @computed_field
    @property
    def field_labels(self) -> dict[str, str]:
        return {name: LABELS.get(name, name) for name in self.fields}


class BulkHistory(BaseModel):
    items: list[BulkSummary]
    total: int
    offset: int
    limit: int


class FieldChange(BaseModel):
    before: Any
    after: Any


class BulkItem(BaseModel):
    resource_id: str
    publication_state: str | None
    before_version: int
    after_version: int | None
    status: Literal["ready", "changed", "unchanged", "conflict", "read_only", "active_job"]
    reason: str | None = Field(
        default=None, description="Why this row is skipped and how to fix it"
    )
    changes: dict[str, FieldChange]


class BulkDetail(BulkSummary):
    warnings: dict[str, int] = {}
    skip_reasons: dict[str, int] = Field(
        default={}, description="Skipped rows across all pages, counted by reason"
    )
    totals: dict[str, int]
    items: list[BulkItem]
    total: int
    offset: int
    limit: int
