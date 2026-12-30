"""Scoped staff asset reads and transactional attachment changes."""

import os
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, insert, select, text, update

from app.activity import activity
from app.domain import DomainError
from app.identity.actors import actor_identity
from app.resources.models import projection_requests, resources
from app.resources.search import resource_visible
from app.resources.validation import VOCABULARY
from app.sets.models import sets

TYPES = {item["name"]: item["id"] for item in VOCABULARY}
TYPE_NAMES = {item["uri"]: item["name"] for item in VOCABULARY}
WRITE = {"assets:manage", "resources:update", "resources:read"}
FILE_SELECT = """SELECT a.*,v.filename,v.media_type,v.byte_count,v.width,v.height,v.checksums,
    v.derivatives,v.original_url,v.object_key,v.preview_key,v.integrity,v.version_id,
    CASE WHEN a.resource_id IS NULL THEN a.set_id ELSE r.set_id END AS current_set
    FROM managed_assets a JOIN asset_versions v ON v.asset_id=a.asset_id AND v.version_number=1
    LEFT JOIN resources r ON r.id=a.resource_id"""
INBOX_OWNER = """(a.inbox_owner_id IS NULL OR a.inbox_owner_id IN
    (SELECT id FROM actors WHERE kind='user' AND subject_key=:subject))"""
SCOPE = """(CASE WHEN a.resource_id IS NULL THEN a.set_id ELSE r.set_id END =
    ANY(cast(:scope AS text[]))
    OR a.inbox_owner_id IS NOT NULL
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
    if set_id is not None and actor.set_ids is not None and set_id not in actor.set_ids:
        raise DomainError(404, "not_found", "Set unavailable")
    rollout = allowed_sets()
    if not WRITE.issubset(actor.permissions) or ("*" not in rollout and set_id not in rollout):
        raise DomainError(403, "permission_denied", "Asset writes are unavailable for this Set")


async def write_set(conn, actor, set_id, *, allow_deleted_inbox=False):
    authorize(actor, set_id)
    if set_id is None:
        return
    writable = await conn.scalar(
        text("""SELECT deleted_at IS NULL OR :allow_deleted
                FROM sets WHERE set_id=:sid FOR SHARE"""),
        {"sid": set_id, "allow_deleted": allow_deleted_inbox},
    )
    if not writable:
        raise DomainError(
            409, "read_only", "Choose an available inbox or attach the file to a Resource."
        )


async def resource(conn, actor, rid, lock=False):
    query = (
        select(resources)
        .outerjoin(sets, resources.c.set_id == sets.c.set_id)
        .where(resources.c.id == rid, resource_visible(actor))
    )
    if lock:
        query = query.with_for_update(of=resources)
    row = (await conn.execute(query)).mappings().first()
    if not row:
        raise DomainError(404, "not_found", "Resource unavailable")
    authorize(actor, row["set_id"])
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
                    + " WHERE a.asset_id=:id AND NOT a.removed AND r.deleted_at IS NULL AND "
                    + INBOX_OWNER
                    + " AND "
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
                "inbox_owner_id",
            )
        },
        "set_id": row["current_set"],
        "has_preview": bool(row["preview_key"]),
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
            resource_id=rid if r["set_id"] is None else None,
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
    await conn.execute(
        insert(projection_requests).values(resource_id=rid, resource_version=revision)
    )


async def edit(conn, actor, aid: UUID, cmd: Edit, version):
    old = await get(conn, actor, aid, True)
    await write_set(
        conn,
        actor,
        old["current_set"],
        allow_deleted_inbox=bool(old["resource_id"] or cmd.remove or cmd.resource_id),
    )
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
        owner=actor_id if not target and old["current_set"] is None and not cmd.remove else None,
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
        text("""UPDATE managed_assets SET resource_id=:rid,set_id=:sid,inbox_owner_id=:owner,
        title=:title,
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
