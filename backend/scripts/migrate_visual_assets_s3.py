"""Reconcile generated imagery with S3. Default mode only reports counts."""

import argparse
import json

from sqlalchemy import func, select, update

from app.services import visual_s3
from db.models import generated_visual_assets as assets
from db.session import sync_engine


def inventory(conn):
    return dict(
        conn.execute(
            select(
                func.count().label("total"),
                func.count(assets.c.object_key).label("objects"),
                func.count(assets.c.body).label("database_bodies"),
                func.coalesce(
                    func.sum(assets.c.byte_size).filter(assets.c.body.is_not(None)), 0
                ).label("database_bytes"),
            )
        )
        .mappings()
        .one()
    )


def migrate(engine, mode, batch_size=100):
    if mode not in {"status", "copy", "retire"} or batch_size < 1:
        raise ValueError("Choose a valid mode and a positive batch size")
    if mode == "retire" and not visual_s3.enabled():
        raise ValueError("Retirement requires S3 delivery mode")
    if mode == "retire":
        with engine.connect() as conn:
            incomplete = conn.scalar(
                select(assets.c.asset_hash).where(assets.c.object_key.is_(None)).limit(1)
            )
            if incomplete:
                raise ValueError("Copy and verify all database images before retiring their bodies")
    cursor = ""
    processed = 0
    if mode != "status":
        while True:
            with engine.connect() as conn:
                keys = conn.scalars(
                    select(assets.c.asset_hash)
                    .where(
                        assets.c.asset_hash > cursor,
                        assets.c.body.is_not(None),
                        assets.c.object_key.is_(None)
                        if mode == "copy"
                        else assets.c.object_key.is_not(None),
                    )
                    .order_by(assets.c.asset_hash)
                    .limit(batch_size)
                ).all()
            if not keys:
                break
            for asset_hash in keys:
                # Lock one row: retries and concurrent renderers cannot clear newer bytes.
                with engine.begin() as conn:
                    row = (
                        conn.execute(
                            select(assets)
                            .where(assets.c.asset_hash == asset_hash)
                            .with_for_update()
                        )
                        .mappings()
                        .first()
                    )
                    if not row or row["body"] is None:
                        continue
                    body = bytes(row["body"])
                    if len(body) != row["byte_size"]:
                        raise ValueError(f"Database size mismatch for {asset_hash}")
                    key = row["object_key"]
                    if mode == "copy":
                        key = visual_s3.put(body, row["content_type"])
                    if not key or visual_s3.get(key) != (body, row["content_type"]):
                        raise ValueError(f"S3 verification failed for {asset_hash}")
                    values = {"object_key": key} if mode == "copy" else {"body": None}
                    conn.execute(
                        update(assets).where(assets.c.asset_hash == asset_hash).values(**values)
                    )
                    processed += 1
            cursor = keys[-1]
    with engine.connect() as conn:
        return {**inventory(conn), "processed": processed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["status", "copy", "retire"], default="status")
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps(migrate(sync_engine, args.mode, args.batch_size), default=str))
