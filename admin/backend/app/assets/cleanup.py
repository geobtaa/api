"""Expire abandoned upload reservations and their private objects."""

import asyncio
import os

from sqlalchemy import text

from app.assets import storage
from app.database import get_engine


def discard(keys):
    for object_key in keys:
        storage.client().delete_object(Bucket=storage.bucket(), Key=object_key)


async def expire(engine):
    await expire_staging(engine)
    retention = os.getenv("ASSET_REMOVAL_RETENTION_DAYS")
    if retention is not None and retention.strip():
        days = int(retention)
        if days < 0:
            raise ValueError("Removal retention must be nonnegative")
        await purge_removed(engine, days)


async def purge_removed(engine, days):
    while True:
        async with engine.begin() as conn:
            row = (
                await conn.execute(
                    text("""SELECT a.asset_id,v.object_key,v.preview_key
                FROM managed_assets a JOIN asset_versions v USING(asset_id)
                WHERE a.removed AND a.purged_at IS NULL AND v.object_key IS NOT NULL
                AND a.removed_at <= now() - make_interval(days => cast(:days AS integer))
                ORDER BY a.removed_at LIMIT 1 FOR UPDATE OF a SKIP LOCKED"""),
                    {"days": days},
                )
            ).first()
            if not row:
                return
            await asyncio.to_thread(discard, [k for k in (row.object_key, row.preview_key) if k])
            await conn.execute(
                text("UPDATE managed_assets SET purged_at=now() WHERE asset_id=:id"),
                {"id": row.asset_id},
            )


async def expire_staging(engine):
    while True:
        async with engine.begin() as conn:
            row = (
                (
                    await conn.execute(
                        text("""SELECT file_key,asset_id,sha256,storage_prefix FROM asset_uploads
                WHERE expires_at<=now() ORDER BY expires_at LIMIT 1 FOR UPDATE SKIP LOCKED""")
                    )
                )
                .mappings()
                .first()
            )
            if not row:
                return
            key = row["file_key"]
            prefix = row["storage_prefix"]
            keys = [storage.staging(prefix, key)]
            if row["asset_id"] is None:
                # Promotion may have finished before its database transaction rolled back.
                keys.extend(
                    [
                        storage.original(prefix, key, row["sha256"]),
                        storage.preview_key(prefix, key, row["sha256"]),
                    ]
                )
            await asyncio.to_thread(discard, keys)
            if row["asset_id"]:
                # Preserve idempotent reservation replay and permanent inbox identity.
                await conn.execute(
                    text("UPDATE asset_uploads SET expires_at='infinity' WHERE file_key=:key"),
                    {"key": key},
                )
            else:
                await conn.execute(
                    text("DELETE FROM asset_uploads WHERE file_key=:key"), {"key": key}
                )


if __name__ == "__main__":
    asyncio.run(expire(get_engine()))
