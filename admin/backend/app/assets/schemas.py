from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class AssetRecord(BaseModel):
    asset_id: UUID | None
    version_id: UUID | None
    bridge_row_id: int | None = None
    legacy_id: str | None
    friendly_id: str | None
    resource_id: str | None
    resource_title: str | None = None
    resource_thumbnail_url: str | None = None
    set_id: str | None
    title: str
    filename: str
    label: str | None
    reference_type: str | None
    thumbnail: bool
    position: int
    revision: int
    created_at: datetime
    media_type: str | None
    original_url: str | None
    byte_count: int | None
    width: int | None
    height: int | None
    derivatives: dict[str, str]
    checksums: dict[str, str]
    integrity: str
    has_preview: bool


class Inventory(BaseModel):
    items: list[AssetRecord]
    total: int
    offset: int
    limit: int


class UploadForm(BaseModel):
    url: str
    fields: dict[str, str]


class Reservation(BaseModel):
    file_key: UUID
    form: UploadForm | None


class SetChoice(BaseModel):
    set_id: str
    title: str


class Options(BaseModel):
    max_upload_bytes: int
    writes_enabled: bool
    can_attach: bool
    personal_inbox: bool
    sets: list[SetChoice]
    deleted_inbox_set_ids: list[str]
    types: list[str]
    download_results: bool
    manifest: bool


class ManifestRow(BaseModel):
    row: int
    file_key: str
    resource_id: str
    reference_type: str
    display_label: str


class PreviewRow(ManifestRow):
    errors: list[str]


class BatchPreview(BaseModel):
    rows: list[PreviewRow]
    preview_hash: str
    valid: bool


class BatchReceipt(BaseModel):
    batch_id: UUID


class ResultRow(ManifestRow):
    disposition: str
    error: str


class BatchResult(BaseModel):
    rows: list[ResultRow]


class EditReceipt(BaseModel):
    asset_id: UUID
    revision: int
