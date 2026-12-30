import asyncio
import csv
import io
import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.dependencies import Database, RequestKey, mutation_header
from app.assets import listing, manifests, ranges, schemas, service, storage, verification
from app.auth import Actor, require_permissions
from app.csv_exchange import safe_cell
from app.domain import DomainError
from app.identity.actors import actor_identity

router = APIRouter(prefix="/admin/assets", tags=["assets"])
delivery = APIRouter(tags=["assets"])
Staff = Annotated[Actor, Depends(require_permissions("resources:read", "resources:update"))]
MUTATE = [Depends(mutation_header)]


class Upload(BaseModel):
    set_id: str | None = Field(default=None, min_length=1, max_length=128)
    resource_id: str | None = Field(default=None, min_length=1, max_length=512)
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    byte_count: int = Field(gt=0)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


class Manifest(BaseModel):
    csv: str = Field(min_length=1, max_length=1_048_576)


class Confirm(Manifest):
    preview_hash: str = Field(pattern="^[a-f0-9]{64}$")


@router.get("", response_model=schemas.Inventory, summary="Search the staff asset inventory")
async def inventory(
    database: Database,
    actor: Staff,
    q: Annotated[str, Query(max_length=512)] = "",
    resource_id: str | None = None,
    inbox: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    async with database.connect() as conn:
        return await listing.page(conn, actor, q, resource_id, inbox, offset, limit)


@router.get(
    "/options",
    response_model=schemas.Options,
    summary="List permitted asset upload Sets and reference types",
)
async def options(actor: Staff, database: Database, resource_id: str | None = None):
    service.scope(actor)
    writable = service.WRITE.issubset(actor.permissions)
    allowed = actor.set_ids if writable else set()
    async with database.connect() as conn:
        result = await conn.execute(
            text("""SELECT set_id,title,deleted_at FROM sets
            WHERE :all_sets OR set_id=ANY(cast(:allowed AS text[])) ORDER BY title,set_id"""),
            {"all_sets": allowed is None, "allowed": sorted(allowed or [])},
        )
        rows = result.mappings().all()
        sets = [row for row in rows if row.deleted_at is None]
        can_attach = False
        if writable and resource_id is not None:
            try:
                await service.resource(conn, actor, resource_id)
                can_attach = True
            except DomainError as error:
                if error.status not in (403, 404, 409):
                    raise
        return {
            "can_attach": can_attach,
            "personal_inbox": writable,
            "writes_enabled": storage.limit() > 0,
            "max_upload_bytes": storage.limit(),
            "download_results": writable,
            "sets": sets,
            "deleted_inbox_set_ids": [row.set_id for row in rows if row.deleted_at is not None],
            "types": list(service.TYPES),
            "manifest": writable and os.getenv("ASSET_MANIFEST_ENABLED", "").lower() == "true",
        }


@router.post(
    "/uploads",
    response_model=schemas.Reservation,
    dependencies=MUTATE,
    summary="Reserve a private asset upload",
)
async def begin_upload(cmd: Upload, actor: Staff, database: Database, key: RequestKey):
    async with database.begin() as conn:
        if cmd.resource_id is not None:
            parent = await service.resource(conn, actor, cmd.resource_id)
            set_id = parent["set_id"]
            if cmd.set_id is not None and cmd.set_id != set_id:
                raise DomainError(422, "invalid_set", "The inbox must match the Resource")
        else:
            set_id = cmd.set_id
            await service.write_set(conn, actor, set_id)
        if cmd.byte_count > storage.limit():
            raise DomainError(422, "invalid_size", "File exceeds the configured limit")
        subject = await actor_identity(conn, actor)
        file_data = {**cmd.model_dump(exclude={"resource_id", "set_id"}), "set_id": set_id}
        data = {**file_data, "key": key, "actor": subject, "prefix": storage.configured_prefix()}
        await conn.execute(
            text("""INSERT INTO asset_uploads
            (file_key,set_id,actor_id,filename,byte_count,sha256,storage_prefix)
            VALUES(:key,:set_id,:actor,:filename,:byte_count,:sha256,:prefix)
            ON CONFLICT DO NOTHING"""),
            data,
        )
        row = (
            (
                await conn.execute(
                    text("""SELECT * FROM asset_uploads WHERE file_key=:key
            AND actor_id=:actor AND (expires_at>now() OR asset_id IS NOT NULL)"""),
                    data,
                )
            )
            .mappings()
            .first()
        )
        if not row or any(row[k] != v for k, v in file_data.items()):
            raise DomainError(
                409, "idempotency_conflict", "File key was used for another upload or expired"
            )
        if row["verification_error"]:
            await conn.execute(
                text("UPDATE asset_uploads SET verification_error=NULL WHERE file_key=:key"),
                {"key": key},
            )
    form = (
        None
        if row["asset_id"]
        else await asyncio.to_thread(
            storage.upload_form, key, cmd.byte_count, row["storage_prefix"]
        )
    )
    return {"file_key": key, "form": form}


@router.post(
    "/uploads/{key}/complete",
    response_model=schemas.AssetRecord,
    dependencies=MUTATE,
    summary="Verify and accept an inbox file",
)
async def complete(key: UUID, actor: Staff, database: Database, request: Request):
    return await verification.complete(database, actor, key, request.app.state.settings.app_version)


@router.post(
    "/uploads/{key}/verify",
    response_model=schemas.AssetRecord,
    dependencies=MUTATE,
    responses={202: {"description": "Verification in progress", "model": type(None)}},
    summary="Start verification or check the result of a previous attempt",
)
async def verify_upload(
    key: UUID,
    actor: Staff,
    database: Database,
    request: Request,
    tasks: BackgroundTasks,
):
    async with database.begin() as conn:
        subject = await actor_identity(conn, actor)
        upload = await verification.reservation(conn, subject, key)
        service.authorize(actor, upload["set_id"])
        if upload["asset_id"]:
            return service.exposed(await service.get(conn, actor, key))
        if error := upload["verification_error"]:
            raise DomainError(**error)
    tasks.add_task(
        verification.complete,
        database,
        actor,
        key,
        request.app.state.settings.app_version,
        background=True,
    )
    return JSONResponse(status_code=202, content=None)


@router.post(
    "/manifests/preview",
    response_model=schemas.BatchPreview,
    dependencies=MUTATE,
    summary="Dry run an asset manifest",
)
async def preview(cmd: Manifest, actor: Staff, database: Database):
    async with database.begin() as conn:
        return await manifests.preview(conn, actor, manifests.parse(cmd.csv))


@router.post(
    "/manifests",
    response_model=schemas.BatchReceipt,
    dependencies=MUTATE,
    summary="Confirm a previewed asset manifest",
)
async def confirm(
    cmd: Confirm, actor: Staff, database: Database, key: RequestKey, request: Request
):
    async with database.begin() as conn:
        return await manifests.confirm(
            conn,
            actor,
            manifests.parse(cmd.csv),
            cmd.preview_hash,
            key,
            request.app.state.settings.app_version,
        )


@router.get(
    "/manifests/{batch_id}",
    response_model=schemas.BatchResult,
    summary="Read manifest results by row",
)
async def results(batch_id: UUID, actor: Staff, database: Database, download: bool = False):
    async with database.connect() as conn:
        rows = await manifests.report(conn, actor, batch_id, download)
    if download:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=["row", *manifests.FIELDS, "disposition", "error"])
        writer.writeheader()
        # Results can contain staff-supplied labels and IDs. Keep formula-like
        # strings literal when the downloaded report is opened in a spreadsheet.
        for row in rows:
            writer.writerow({k: safe_cell(v) if isinstance(v, str) else v for k, v in row.items()})
        return Response(
            out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="asset-results.csv"'},
        )
    return {"rows": rows}


@router.patch(
    "/{aid}",
    response_model=schemas.EditReceipt,
    dependencies=MUTATE,
    summary="Edit, move or remove an asset",
)
async def edit(aid: UUID, cmd: service.Edit, actor: Staff, database: Database, request: Request):
    async with database.begin() as conn:
        return await service.edit(conn, actor, aid, cmd, request.app.state.settings.app_version)


@router.get(
    "/{aid}/file",
    status_code=307,
    response_class=RedirectResponse,
    summary="Open a staff asset original or preview",
)
async def file(aid: UUID, actor: Staff, database: Database, preview: bool = False):
    async with database.connect() as conn:
        a = await service.get(conn, actor, aid)
    key = a["preview_key"] if preview else a["object_key"]
    if not key:
        raise DomainError(404, "not_found", "File unavailable")
    url = await asyncio.to_thread(storage.signed_url, key, preview, a["filename"])
    return RedirectResponse(url, headers={"Cache-Control": "private, no-store"})


AssetExtension = Literal["pmtiles", "geojson", "parquet", "tif"]
BINARY_CONTENT = {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}


@delivery.head("/asset-files/{version_id}.{extension}", include_in_schema=False)
async def published_reader_head(version_id: UUID, extension: AssetExtension, database: Database):
    row = await _published_version(version_id, database)
    return Response(
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(row.byte_count),
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
        },
    )


@delivery.get(
    "/asset-files/{version_id}.{extension}",
    summary="Open a published asset in a browser-based data reader",
    response_class=Response,
    responses={
        200: {"content": BINARY_CONTENT},
        307: {"description": "Redirect to the requested bytes"},
        416: {"description": "Invalid range"},
    },
)
async def published_reader(
    version_id: UUID, extension: AssetExtension, database: Database, request: Request
):
    row = await _published_version(version_id, database)
    if "range" in request.headers:
        return _range_redirect(version_id, row.byte_count, request.headers["range"])
    # A full read (e.g. GeoJSON) must also be readable cross-origin. The
    # separate original download route still redirects to signed storage.
    return await ranges.stream_file(row.object_key, row.filename, row.byte_count)


def _range_redirect(version_id: UUID, size: int, header: str):
    # Carry offsets on the same origin in case the client drops Range.
    start, end = ranges.byte_range(header, size)
    return RedirectResponse(
        f"./{version_id}/bytes/{start}-{end}",
        headers={"Cache-Control": "no-store", "Accept-Ranges": "bytes", "Vary": "Range"},
    )


@delivery.get(
    "/asset-files/{version_id}",
    status_code=307,
    response_class=RedirectResponse,
    summary="Download an open published asset",
    responses={416: {"description": "Invalid range"}},
)
async def published_file(version_id: UUID, database: Database, request: Request):
    row = await _published_version(version_id, database)
    if "range" in request.headers:
        return _range_redirect(version_id, row.byte_count, request.headers["range"])
    return RedirectResponse(
        await asyncio.to_thread(storage.signed_url, row.object_key, False, row.filename),
        headers={"Cache-Control": "no-store", "Accept-Ranges": "bytes", "Vary": "Range"},
    )


@delivery.get(
    "/asset-files/{version_id}/bytes/{interval}",
    status_code=206,
    response_class=Response,
    summary="Read a byte range of an open published asset",
    responses={
        206: {"content": BINARY_CONTENT},
        416: {"description": "Invalid range"},
    },
)
async def published_bytes(version_id: UUID, interval: str, database: Database):
    row = await _published_version(version_id, database)
    start, end = ranges.byte_range(f"bytes={interval}", row.byte_count)
    return await ranges.stream_file(row.object_key, row.filename, row.byte_count, (start, end))


async def _published_version(version_id: UUID, database: Database):
    async with database.connect() as conn:
        row = (
            await conn.execute(
                text("""SELECT v.object_key,v.filename,v.byte_count
            FROM asset_versions v JOIN managed_assets a
            USING(asset_id) JOIN resources r ON r.id=a.resource_id WHERE v.version_id=:id
            AND NOT a.removed AND r.deleted_at IS NULL AND r.publication_state='published'
                AND NOT coalesce(r.gbl_suppressed_b,false)
            AND lower(r."dct_accessRights_s")='public' AND v.integrity='verified'"""),
                {"id": version_id},
            )
        ).first()
    if not row or not row.object_key:
        raise DomainError(404, "not_found", "File unavailable")
    return row
