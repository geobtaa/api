"""Preview each attachment and queue eligible rows, grouped by optional managing Set."""

import csv
import io
import json
import os
from uuid import UUID, uuid4

from sqlalchemy import insert, select, text, update

from app.assets import service
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.jobs.models import items, jobs
from app.resources.models import resources
from app.resources.search import resource_visible
from app.resources.service import digest
from app.sets.models import sets

FIELDS = ("file_key", "resource_id", "reference_type", "display_label")


def parse(content):
    try:
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")), strict=True)
        if sorted(reader.fieldnames or []) not in (sorted(FIELDS), sorted(FIELDS[:-1])):
            raise ValueError("Expected CSV columns: " + ", ".join(FIELDS))
        rows = list(reader)
        if not 1 <= len(rows) <= 500:
            raise ValueError("Supply 1–500 CSV rows")
        parsed = []
        for row in rows:
            values = {name: row.get(name) or "" for name in FIELDS}
            if None in row or None in row.values():
                values["invalid_columns"] = True
            parsed.append(values)
        return parsed
    except (csv.Error, ValueError) as exc:
        raise DomainError(422, "invalid_manifest", str(exc)) from exc


def authorize(actor):
    service.authorize(actor, None)
    if os.getenv("ASSET_MANIFEST_ENABLED", "").lower() != "true":
        raise DomainError(403, "manifest_disabled", "Manifest application is disabled")


async def preview(conn, actor, rows):
    authorize(actor)
    seen = set()
    results = []
    for n, input_row in enumerate(rows, 1):
        row = {**input_row, "row": n, "errors": []}
        if row.get("invalid_columns"):
            row["errors"].append("Match the number of cells to the CSV header")
        try:
            key = UUID(row["file_key"])
            if key in seen:
                row["errors"].append("Remove the duplicate file key or choose another file")
            asset = await service.get(conn, actor, key)
            await service.write_set(conn, actor, asset["current_set"], allow_deleted_inbox=True)
            if asset["resource_id"] or asset["integrity"] != "verified":
                row["errors"].append("Choose a verified inbox file")
            row["inbox_set"] = asset["current_set"]
            row["asset_revision"] = asset["revision"]
        except ValueError, DomainError:
            row["errors"].append("Choose a file key from your accessible inbox")
        try:
            r = await service.resource(conn, actor, row["resource_id"])
            row.update(set_id=r["set_id"], resource_version=r["lock_version"])
        except DomainError:
            row["errors"].append("Check the ID and choose a Resource you can edit")
        if row["reference_type"] not in service.TYPES:
            row["errors"].append("Choose a supported reference type")
        if len(row["display_label"]) > 255:
            row["errors"].append("Shorten the display label to 255 characters or fewer")
        if not row["errors"]:
            seen.add(key)
        results.append(row)
    return {
        "rows": results,
        "preview_hash": digest(results),
        "valid": any(not r["errors"] for r in results),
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
    if result["preview_hash"] != preview_hash:
        raise DomainError(
            409, "stale_preview", "The manifest or its records changed. Preview again."
        )
    ready = [row for row in result["rows"] if not row["errors"]]
    if not ready:
        raise DomainError(422, "no_ready_rows", "Correct at least one row and preview again.")
    batch_id = uuid4()
    await conn.execute(
        text(
            "INSERT INTO asset_batches(batch_id,actor_id,manifest) "
            "VALUES(:id,:actor,cast(:rows AS jsonb))"
        ),
        {"id": batch_id, "actor": actor_id, "rows": json.dumps(result["rows"])},
    )
    for sid in dict.fromkeys(r["set_id"] for r in ready):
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
                for r in ready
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
    service.authorize(actor, None)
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
    if not batch:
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
    # A report belongs to its submitter. Recheck both ends of queued transfers
    # against current access, including Resources reassigned after execution.
    manifest = batch["manifest"]
    queued = {item["position"]: item for item in rows}
    targets = set()
    for row in manifest:
        if row["row"] not in queued:
            continue
        targets.add(row["resource_id"])
        for sid in (row.get("inbox_set"), row.get("set_id")):
            if sid is not None and actor.set_ids is not None and sid not in actor.set_ids:
                raise DomainError(404, "not_found", "Batch unavailable")
    visible = await conn.scalars(
        select(resources.c.id)
        .outerjoin(sets, sets.c.set_id == resources.c.set_id)
        .where(resources.c.id.in_(targets), resource_visible(actor))
    )
    if targets != set(visible):
        raise DomainError(404, "not_found", "Batch unavailable")
    results = []
    for row in manifest:
        item = queued.get(row["row"])
        results.append(
            {
                "row": row["row"],
                **{f: row[f] for f in FIELDS},
                "disposition": item["disposition"] if item else "excluded",
                "error": (item["details"].get("error") or item["details"].get("code", ""))
                if item
                else "; ".join(row["errors"]),
            }
        )
    return results
