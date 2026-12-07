"""Scoped staff asset reads and transactional attachment changes."""

import os
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, insert, select, text, update

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources.models import projection_requests, resources
from app.resources.validation import VOCABULARY

TYPES = {item["name"]: item["id"] for item in VOCABULARY}
TYPE_NAMES = {item["uri"]: item["name"] for item in VOCABULARY}
WRITE = {"assets:manage", "resources:update", "resources:read"}
FILE_SELECT = """SELECT a.*,v.filename,v.media_type,v.byte_count,v.width,v.height,v.checksums,
    v.derivatives,v.original_url,v.object_key,v.preview_key,v.integrity,v.version_id,
    CASE WHEN a.resource_id IS NULL THEN a.set_id ELSE r.set_id END AS current_set
    FROM managed_assets a JOIN asset_versions v ON v.asset_id=a.asset_id AND v.version_number=1
    LEFT JOIN resources r ON r.id=a.resource_id"""
SCOPE = """(CASE WHEN a.resource_id IS NULL THEN a.set_id ELSE r.set_id END =
    ANY(cast(:scope AS text[]))
    OR :global AND (a.resource_id IS NULL OR r.set_id IS NOT NULL)
    OR a.resource_id IS NOT NULL AND r.set_id IS NULL AND (:intake OR r.created_by_actor_id IN
        (SELECT id FROM actors WHERE kind='user' AND subject_key=:subject)))"""


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(gt=0)
    resource_id: str | None = Field(default=None, min_length=1, max_length=512)
    title: str = Field(min_length=1, max_length=500)
    label: str | None = Field(default=None, max_length=255)
    reference_type: str | None = None
    thumbnail: bool = False
    remove: bool = False


def scope(actor):
    if (
        actor.kind != "user"
        or "resources:read" not in actor.permissions
        or "resources:update" not in actor.permissions
    ):
        raise DomainError(403, "permission_denied", "Staff Resource access required")
    return {
        "scope": list(actor.set_ids or []),
        "global": actor.set_ids is None,
        "intake": "resources:intake-manage" in actor.permissions,
        "subject": actor.actor_id,
    }


def allowed_sets():
    return {v.strip() for v in os.getenv("ASSET_WRITE_SETS", "").split(",") if v.strip()}


def authorize(actor, set_id):
    scope(actor)
    if set_id is None or actor.set_ids is not None and set_id not in actor.set_ids:
        raise DomainError(404, "not_found", "Set unavailable")
    if not WRITE.issubset(actor.permissions) or set_id not in allowed_sets():
        raise DomainError(403, "permission_denied", "Asset writes are unavailable for this Set")


async def write_set(conn, actor, set_id):
    authorize(actor, set_id)
    status = await conn.scalar(
        text("SELECT status FROM sets WHERE set_id=:sid FOR SHARE"), {"sid": set_id}
    )
    if status != "active":
        raise DomainError(409, "read_only", "Choose an active Set")


async def resource(conn, actor, rid, lock=False):
    query = select(resources).where(resources.c.id == rid)
    if lock:
        query = query.with_for_update()
    row = (await conn.execute(query)).mappings().first()
    if not row:
        raise DomainError(404, "not_found", "Resource unavailable")
    await write_set(conn, actor, row["set_id"])
    if row["publication_state"] not in ("draft", "published") or row["gbl_suppressed_b"]:
        raise DomainError(409, "read_only", "Resource is not editable")
    if (
        row["publication_state"] == "published"
        and "resources:edit-published" not in actor.permissions
    ):
        raise DomainError(
            403, "permission_denied", "Published Resource editing permission required"
        )
    return row


async def get(conn, actor, aid, lock=False):
    row = (
        (
            await conn.execute(
                text(
                    FILE_SELECT
                    + " WHERE a.asset_id=:id AND NOT a.removed AND "
                    + SCOPE
                    + (" FOR UPDATE OF a" if lock else "")
                ),
                {**scope(actor), "id": aid},
            )
        )
        .mappings()
        .first()
    )
    if not row:
        raise DomainError(404, "not_found", "Asset unavailable")
    return row


def exposed(row):
    return {
        **{
            k: v
            for k, v in row.items()
            if k
            not in (
                "object_key",
                "preview_key",
                "distribution_id",
                "attachment_id",
                "original_resource_id",
                "set_id",
                "current_set",
            )
        },
        "set_id": row["current_set"],
        "has_preview": bool(row["preview_key"]),
    }


async def page(conn, actor, q, rid, inbox, offset, limit):
    where = " WHERE NOT a.removed AND " + SCOPE
    params = {**scope(actor), "limit": limit, "offset": offset}
    if q:
        where += """ AND (a.asset_id::text=:q OR a.legacy_id=:q OR a.friendly_id=:q OR
            a.resource_id=:q OR strpos(lower(v.filename),lower(:q))>0 OR
            strpos(lower(a.title),lower(:q))>0 OR
                to_char(a.created_at AT TIME ZONE 'UTC','YYYY-MM-DD')=:q)"""
        params["q"] = q
    if rid is not None:
        where += " AND a.resource_id=:rid"
        params["rid"] = rid
    if inbox:
        where += " AND a.resource_id IS NULL"
    total = await conn.scalar(
        text("SELECT count(*) FROM (" + FILE_SELECT + where + ") inventory"), params
    )
    ordering = "a.position,a.attachment_id,a.asset_id" if rid else "a.created_at DESC,a.asset_id"
    rows = await conn.execute(
        text(FILE_SELECT + where + " ORDER BY " + ordering + " LIMIT :limit OFFSET :offset"),
        params,
    )
    return {
        "items": [exposed(r) for r in rows.mappings()],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def public_url(asset):
    if asset["original_url"]:
        return asset["original_url"]
    base = os.getenv("ASSET_DELIVERY_BASE", "").rstrip("/")
    if not base.startswith(("https://", "http://localhost:")):
        raise DomainError(503, "delivery_unavailable", "Asset delivery URL is not configured")
    return f"{base}/{asset['version_id']}"


def display_size(size):
    if size == 1:
        return "1 Byte"
    value = float(size)
    for unit in ("Bytes", "KB", "MB", "GB"):
        if value < 1024:
            return f"{float(f'{value:.3g}'):g} {unit}"
        value /= 1024
    return f"{float(f'{value:.3g}'):g} TB"


async def record_change(conn, actor, actor_id, r, aid, version, *, update_size):
    rid = r["id"]
    changes = {}
    if update_size:
        size = await conn.scalar(
            text("SELECT coalesce(sum(file_size),0) FROM resource_assets WHERE resource_id=:rid"),
            {"rid": rid},
        )
        changes["gbl_fileSize_s"] = display_size(size)
    revision = await conn.scalar(
        update(resources)
        .where(resources.c.id == rid)
        .values(
            lock_version=resources.c.lock_version + 1,
            updated_at=func.now(),
            gbl_mdModified_dt=func.timezone("UTC", func.now()),
            **changes,
        )
        .returning(resources.c.lock_version)
    )
    await conn.execute(
        insert(activity).values(
            id=uuid4(),
            set_id=r["set_id"],
            actor_id=actor_id,
            actor_display_name=actor.display_name,
            action="resource.updated",
            software_version=version,
            correlation_id=aid,
            idempotency_key=uuid4(),
            details={
                "resource_id": rid,
                "asset_id": str(aid),
                "lock_version": revision,
                "fields": ["assets"],
            },
        )
    )
    if r["publication_state"] == "published":
        await conn.execute(
            insert(projection_requests).values(resource_id=rid, resource_version=revision)
        )


async def edit(conn, actor, aid: UUID, cmd: Edit, version):
    old = await get(conn, actor, aid, True)
    await write_set(conn, actor, old["current_set"])
    if old["revision"] != cmd.revision:
        raise DomainError(409, "stale_version", "Reload the asset before editing")
    reference_type = TYPE_NAMES.get(cmd.reference_type, cmd.reference_type)
    if reference_type and reference_type not in TYPES:
        raise DomainError(422, "invalid_type", "Unknown reference type")
    if cmd.thumbnail and not (old["media_type"] or "").startswith("image/"):
        raise DomainError(422, "invalid_thumbnail", "Select an image for the thumbnail")
    target = None if cmd.remove else cmd.resource_id
    parents = {
        rid: await resource(conn, actor, rid, True)
        for rid in sorted({old["resource_id"], target} - {None})
    }
    actor_id = await actor_identity(conn, actor)
    args = dict(
        id=aid,
        rid=target,
        sid=parents[target]["set_id"] if target else old["current_set"],
        title=cmd.title,
        label=cmd.label,
        ref=reference_type,
        thumb=cmd.thumbnail,
        removed=cmd.remove,
        pos=old["position"],
        attachment=None,
        dist=None,
    )
    # An identifier alone is insufficient evidence of ownership of an edited link.
    if old["distribution_id"]:
        await conn.execute(
            text("""DELETE FROM resource_distributions WHERE id=:dist AND
            resource_id=:rid AND url=:url AND distribution_type_id=:kind AND
            (label IS NOT DISTINCT FROM :label OR label IS NULL AND :adopted)"""),
            dict(
                dist=old["distribution_id"],
                rid=old["resource_id"],
                url=public_url(old),
                kind=TYPES.get(TYPE_NAMES.get(old["reference_type"], old["reference_type"])),
                adopted=bool(old["legacy_id"]),
                label=old["label"] or old["filename"],
            ),
        )
    if old["attachment_id"] and not target:
        await conn.execute(
            text("DELETE FROM resource_assets WHERE id=:id AND resource_id=:rid"),
            {"id": old["attachment_id"], "rid": old["resource_id"]},
        )
    if target:
        if target != old["resource_id"]:
            args["pos"] = await conn.scalar(
                text(
                    "SELECT coalesce(max(position),0)+1 FROM resource_assets WHERE resource_id=:rid"
                ),
                args,
            )
        link = public_url(old)
        if cmd.thumbnail and (not old["thumbnail"] or target != old["resource_id"]):
            await conn.execute(
                text(
                    "UPDATE managed_assets SET thumbnail=false,revision=revision+1 "
                    "WHERE resource_id=:rid AND thumbnail AND asset_id<>:id"
                ),
                args,
            )
            await conn.execute(
                text(
                    "UPDATE resource_assets SET thumbnail=false "
                    "WHERE resource_id=:rid AND thumbnail"
                ),
                args,
            )
        if old["attachment_id"]:
            args["attachment"] = await conn.scalar(
                text("""UPDATE resource_assets SET resource_id=:rid,
                title=:title,label=:label,dct_references_uri_key=:ref,thumbnail=:thumb,position=:pos
                WHERE id=:prior AND resource_id=:source RETURNING id"""),
                {**args, "prior": old["attachment_id"], "source": old["resource_id"]},
            )
            if args["attachment"] is None:
                raise DomainError(
                    409, "attachment_changed", "Reconcile the missing attachment before editing"
                )
        else:
            args["attachment"] = await conn.scalar(
                text("""INSERT INTO resource_assets(resource_id,title,label,
                dct_references_uri_key,thumbnail,position,file_url,file_mime_type,file_size,file_width,file_height,
                file_md5,file_sha1,file_sha512,bridge_asset_id,friendlier_id,bridge_parent_id)
                VALUES(:rid,:title,:label,:ref,:thumb,:pos,:url,:media,:size,:width,:height,
                :md5,:sha1,:sha512,:legacy,:friendly,:parent) RETURNING id"""),
                {
                    **args,
                    "url": link,
                    "media": old["media_type"],
                    "size": old["byte_count"],
                    "width": old["width"],
                    "height": old["height"],
                    "legacy": old["legacy_id"],
                    "friendly": old["friendly_id"],
                    "parent": old.get("bridge_parent_id"),
                    **{k: old["checksums"].get(k) for k in ("md5", "sha1", "sha512")},
                },
            )
        if reference_type:
            args["dist"] = await conn.scalar(
                text("""INSERT INTO resource_distributions(resource_id,
                distribution_type_id,url,label,position) VALUES(:rid,:kind,:url,:label,:pos)
                ON CONFLICT(resource_id,distribution_type_id,url) DO NOTHING RETURNING id"""),
                {
                    **args,
                    "kind": TYPES[reference_type],
                    "url": link,
                    "label": cmd.label or old["filename"],
                },
            )
    await conn.execute(
        text("""UPDATE managed_assets SET resource_id=:rid,set_id=:sid,title=:title,
        label=:label,reference_type=:ref,thumbnail=:thumb,position=:pos,removed=:removed,
        removed_at=CASE WHEN :removed THEN now() END, attachment_id=:attachment,
        distribution_id=:dist,revision=revision+1 WHERE asset_id=:id"""),
        args,
    )
    for parent in parents.values():
        await conn.execute(
            text("INSERT INTO asset_managed_resources VALUES(:rid) ON CONFLICT DO NOTHING"),
            {"rid": parent["id"]},
        )
        await record_change(
            conn,
            actor,
            actor_id,
            parent,
            aid,
            version,
            update_size=not (cmd.thumbnail if target == parent["id"] else old["thumbnail"]),
        )
    if not parents:
        await inbox_activity(
            conn, actor, actor_id, args["sid"], aid, version, "removed" if cmd.remove else "edited"
        )
    return {"asset_id": aid, "revision": cmd.revision + 1}


async def inbox_activity(conn, actor, actor_id, sid, aid, version, event):
    await conn.execute(
        insert(activity).values(
            id=uuid4(),
            set_id=sid,
            actor_id=actor_id,
            actor_display_name=actor.display_name,
            action="asset.updated",
            software_version=version,
            correlation_id=aid,
            idempotency_key=uuid4(),
            details={"asset_id": str(aid), "event": event},
        )
    )
