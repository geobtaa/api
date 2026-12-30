"""Complete a staged upload once, including when multiple browser polls overlap."""

import asyncio
import json
import logging

from sqlalchemy import text

from app.assets import service, storage
from app.domain import DomainError
from app.identity.actors import actor_identity


async def reservation(conn, subject, key, lock=""):
    row = (
        (
            await conn.execute(
                text(
                    """SELECT * FROM asset_uploads WHERE file_key=:key
        AND actor_id=:actor AND (expires_at>now() OR asset_id IS NOT NULL)"""
                    + lock
                ),
                {"key": key, "actor": subject},
            )
        )
        .mappings()
        .first()
    )
    if not row and lock != " FOR UPDATE SKIP LOCKED":
        raise DomainError(404, "not_found", "Upload expired or unavailable")
    return row


async def complete(database, actor, key, version, *, background=False) -> dict | None:
    async with database.begin() as conn:
        subject = await actor_identity(conn, actor)
        upload = await reservation(
            conn, subject, key, " FOR UPDATE SKIP LOCKED" if background else " FOR UPDATE"
        )
        if upload is None or (background and upload["verification_error"]):
            return None
        service.authorize(actor, upload["set_id"])
        if not upload["asset_id"]:
            try:
                verified = await asyncio.to_thread(storage.promote, upload)
            except Exception as exc:
                if not background:
                    raise
                if isinstance(exc, DomainError):
                    error = exc
                else:
                    logging.getLogger(__name__).exception("Asset verification failed for %s", key)
                    error = DomainError(
                        503, "verification_unavailable", "Verification failed. Retry the upload."
                    )
                await conn.execute(
                    text("""UPDATE asset_uploads SET verification_error=CAST(:error AS jsonb)
                    WHERE file_key=:key"""),
                    {
                        "key": key,
                        "error": json.dumps(
                            {"status": error.status, "code": error.code, "message": error.message}
                        ),
                    },
                )
                return None
            data = {**upload, **verified, "sums": json.dumps({"sha256": upload["sha256"]})}
            await conn.execute(
                text("""INSERT INTO managed_assets(asset_id,set_id,title,inbox_owner_id)
                VALUES(:file_key,:set_id,:filename,cast(:owner AS uuid))"""),
                {**data, "owner": subject if upload["set_id"] is None else None},
            )
            await conn.execute(
                text("""INSERT INTO asset_versions(version_id,asset_id,filename,media_type,
                byte_count,width,height,checksums,object_key,preview_key,integrity)
                VALUES(:file_key,:file_key,:filename,:media_type,:byte_count,:width,:height,
                cast(:sums AS jsonb),:object_key,:preview_key,'verified')"""),
                data,
            )
            await conn.execute(
                text("UPDATE asset_uploads SET asset_id=file_key WHERE file_key=:file_key"), data
            )
            await service.inbox_activity(
                conn,
                actor,
                subject,
                upload["set_id"],
                key,
                version,
                "uploaded",
            )
        asset = service.exposed(await service.get(conn, actor, key))
    return asset
