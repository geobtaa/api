"""Preflight all manifest rows together, then execute Set-scoped durable jobs."""

import csv
import io
import json
import os
from uuid import UUID, uuid4

from sqlalchemy import insert, text, update

from app.assets import service
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.jobs.models import items, jobs
from app.jobs.service import REQUIRED
from app.resources.service import digest

FIELDS = ("file_key", "resource_id", "reference_type", "display_label")


def parse(content):
    try:
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")), strict=True)
        if sorted(reader.fieldnames or []) != sorted(FIELDS):
            raise ValueError("Expected CSV columns: " + ", ".join(FIELDS))
        rows = list(reader)
        if not 1 <= len(rows) <= 500 or any(None in r or None in r.values() for r in rows):
            raise ValueError("Supply 1–500 complete CSV rows")
        return rows
    except (csv.Error, ValueError) as exc:
        raise DomainError(422, "invalid_manifest", str(exc)) from exc


def authorize(actor):
    if not (REQUIRED | service.WRITE).issubset(actor.permissions) or actor.kind != "user":
        raise DomainError(403, "permission_denied", "Asset upload and job permissions required")
    if os.getenv("ASSET_MANIFEST_ENABLED", "").lower() != "true":
        raise DomainError(403, "manifest_disabled", "Manifest application is disabled")


async def preview(conn, actor, rows):
    authorize(actor)
    seen = set()
    results = []
    for n, input_row in enumerate(rows, 1):
        row = {**input_row, "row": n, "errors": []}
        try:
            key = UUID(row["file_key"])
            if key in seen:
                row["errors"].append("File key appears more than once")
            seen.add(key)
            asset = await service.get(conn, actor, key)
            await service.write_set(conn, actor, asset["current_set"], allow_deleted_inbox=True)
            if asset["resource_id"] or asset["integrity"] != "verified":
                row["errors"].append("Choose a verified inbox file")
            row["inbox_set"] = asset["current_set"]
            row["asset_revision"] = asset["revision"]
        except ValueError, DomainError:
            row["errors"].append("Unknown or inaccessible inbox file")
        try:
            r = await service.resource(conn, actor, row["resource_id"])
            if r["set_id"] is None:
                row["errors"].append("Use Manage to attach a file to a standalone Resource.")
            row.update(set_id=r["set_id"], resource_version=r["lock_version"])
        except DomainError:
            row["errors"].append("Unknown, inaccessible or non-editable Resource")
        if row["reference_type"] not in service.TYPES:
            row["errors"].append("Unknown reference type")
        if len(row["display_label"]) > 255:
            row["errors"].append("Display label exceeds 255 characters")
        results.append(row)
    return {
        "rows": results,
        "preview_hash": digest(results),
        "valid": all(not r["errors"] for r in results),
    }


async def confirm(conn, actor, rows, preview_hash, key, version):
    authorize(actor)
    actor_id = await actor_identity(conn, actor)
    from app.sets.membership import receipt
    from app.sets.models import commands

    criteria, prior = await receipt(
        conn, actor_id, "asset-manifest", key, {"rows": rows, "hash": preview_hash}
    )
    if prior:
        return prior
    result = await preview(conn, actor, rows)
    if not result["valid"] or result["preview_hash"] != preview_hash:
        raise DomainError(409, "stale_preview", "Correct the errors and preview the manifest again")
    batch_id = uuid4()
    await conn.execute(
        text(
            "INSERT INTO asset_batches(batch_id,actor_id,manifest) "
            "VALUES(:id,:actor,cast(:rows AS jsonb))"
        ),
        {"id": batch_id, "actor": actor_id, "rows": json.dumps(result["rows"])},
    )
    for sid in sorted({r["set_id"] for r in result["rows"]}):
        job_id = uuid4()
        await conn.execute(
            insert(jobs).values(
                job_id=job_id,
                set_id=sid,
                actor_id=actor_id,
                operation="assets.attach",
                idempotency_key=key,
                request_hash=preview_hash,
                software_version=version,
            )
        )
        await conn.execute(
            text("INSERT INTO asset_batch_jobs VALUES(:batch,:job)"),
            {"batch": batch_id, "job": job_id},
        )
        await conn.execute(
            insert(items),
            [
                dict(
                    job_id=job_id,
                    position=r["row"],
                    resource_id=r["resource_id"],
                    resource_version=r["resource_version"],
                    file_key=UUID(r["file_key"]),
                    details={k: v for k, v in r.items() if k != "inbox_set"},
                )
                for r in result["rows"]
                if r["set_id"] == sid
            ],
        )
    response = {"batch_id": str(batch_id)}
    await conn.execute(update(commands).where(*criteria).values(response=response))
    return response


async def apply_item(conn, actor, job, item):
    row = item["details"]
    try:
        async with conn.begin_nested():
            authorize(actor)
            aid = UUID(row["file_key"])
            asset = await service.get(conn, actor, aid, True)
            rid = item["resource_id"]
            resource = await service.resource(conn, actor, rid, True)
            advanced = await conn.scalar(
                text("""SELECT count(*) FROM job_items WHERE job_id=:job
                AND resource_id=:rid AND disposition='applied'"""),
                {"job": job["job_id"], "rid": rid},
            )
            if (
                resource["set_id"] != job["set_id"]
                or resource["lock_version"] != item["resource_version"] + advanced
            ):
                raise DomainError(409, "resource_changed", "Resource changed since preview")
            command = service.Edit(
                revision=row["asset_revision"],
                resource_id=rid,
                title=asset["title"],
                label=row["display_label"] or None,
                reference_type=row["reference_type"],
            )
            await service.edit(conn, actor, aid, command, job["software_version"])
        return "applied", row
    except DomainError as exc:
        return "conflicted" if exc.status == 409 else "rejected", {**row, "error": exc.message}


async def report(conn, actor, batch_id, download=False):
    authorize_read = service.scope(actor)
    batch = (
        (
            await conn.execute(
                text("""SELECT b.* FROM asset_batches b JOIN actors a ON a.id=b.actor_id
        WHERE b.batch_id=:id AND a.kind='user' AND a.subject_key=:subject"""),
                {"id": batch_id, "subject": actor.actor_id},
            )
        )
        .mappings()
        .first()
    )
    if (
        not batch
        or "jobs:read" not in actor.permissions
        or (download and "jobs:artifacts:read" not in actor.permissions)
    ):
        raise DomainError(404, "not_found", "Batch unavailable")
    rows = (
        (
            await conn.execute(
                text("""SELECT i.position,i.disposition,i.details,j.state,j.set_id
        FROM asset_batch_jobs b JOIN jobs j USING(job_id) JOIN job_items i USING(job_id)
        WHERE b.batch_id=:id ORDER BY i.position"""),
                {"id": batch_id},
            )
        )
        .mappings()
        .all()
    )
    if any(not authorize_read["global"] and r["set_id"] not in actor.set_ids for r in rows):
        raise DomainError(404, "not_found", "Batch unavailable")
    # Source inbox permissions can change independently of target Set permissions.
    for row in batch["manifest"]:
        if actor.set_ids is not None and row.get("inbox_set") not in actor.set_ids:
            raise DomainError(404, "not_found", "Batch unavailable")
    return [
        {
            "row": item["position"],
            **{f: batch["manifest"][item["position"] - 1][f] for f in FIELDS},
            "disposition": item["disposition"],
            "error": item["details"].get("error") or item["details"].get("code", ""),
        }
        for item in rows
    ]
