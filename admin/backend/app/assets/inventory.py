"""Read-only Rails adoption. File bytes and public URLs remain in their original store."""

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text

from app.database import get_engine


async def adopt(conn, rails=None, inbox_set=None):
    rows = (
        (
            await conn.execute(
                text("""SELECT a.*, r.set_id, r.id AS parent,
            source.asset->'file'->'metadata' AS bridge_metadata
        FROM resource_assets a LEFT JOIN resources r ON r.id=a.resource_id
        LEFT JOIN alpha_bridge_state b ON b.resource_id=a.resource_id
        LEFT JOIN LATERAL (SELECT entry AS asset FROM jsonb_array_elements(
            b.source_record->'assets') entry WHERE entry->>'id'=a.bridge_asset_id LIMIT 1
        ) source ON true
        ORDER BY a.id""")
            )
        )
        .mappings()
        .all()
    )
    counts = Counter()
    problems = []
    legacy = {}
    duplicates = set()
    for row in rails or []:
        key = str(row["id"])
        if key in legacy:
            problems.append([key, "duplicate Rails asset ID"])
            duplicates.add(key)
            continue
        legacy[key] = row
    owned_attachments = set(
        await conn.scalars(text("SELECT attachment_id FROM managed_assets WHERE legacy_id IS NULL"))
    )
    # GEOMG-created compatibility rows have no Rails ID and are outside adoption.
    rows = [r for r in rows if r["bridge_asset_id"] is not None or r["id"] not in owned_attachments]
    ids = Counter(str(r["bridge_asset_id"]) for r in rows)
    references = Counter(
        (r["resource_id"], r["dct_references_uri_key"], r["file_url"]) for r in rows
    )
    candidates = [(dict(r), legacy.get(str(r["bridge_asset_id"]), {})) for r in rows]
    for key, entry in legacy.items():
        if key not in ids:
            if entry.get("resource_id") is not None:
                problems.append([key, "attached in Rails only"])
                continue
            candidates.append(({}, entry))
    known_sets = set(await conn.scalars(text("SELECT set_id FROM sets")))
    for row, original in candidates:
        key = str(row.get("bridge_asset_id") or original.get("id") or "")
        if key in duplicates:
            continue
        parent = row.get("parent")
        url = row.get("file_url") or original.get("url")
        if (
            not key
            or ids[key] > 1
            or (row and not parent)
            or (original and original.get("resource_id") != parent)
        ):
            problems.append([key, "unresolved or ambiguous parent/identity"])
            continue
        reviewed_set = original.get("set_id") or inbox_set
        if not parent and reviewed_set not in known_sets:
            problems.append([key, "unassigned asset requires inbox Set"])
            continue
        if rails is not None and not original:
            problems.append([key, "attached in bridge only"])
        if not url or original.get("exists") is False:
            problems.append([key, "missing original"])
        if url and urlsplit(url).scheme not in ("https", "http"):
            problems.append([key, "invalid original URL"])
            continue
        asset_id = uuid5(NAMESPACE_URL, "geomg:kithe:asset:" + key)
        info = {**(row.get("bridge_metadata") or {}), **(original.get("metadata") or {})}
        filename = (
            info.get("filename")
            or (unquote(urlsplit(url).path.rsplit("/", 1)[-1]) if url else None)
            or row.get("title")
            or key
        )
        values = dict(
            id=asset_id,
            legacy=key,
            friendly=row.get("friendlier_id") or original.get("friendly_id"),
            rid=parent,
            sid=row.get("set_id") if parent else reviewed_set,
            attachment=row.get("id"),
            title=row.get("title") or original.get("title") or filename,
            label=row.get("label") or original.get("label"),
            ref=row.get("dct_references_uri_key") or original.get("reference_type"),
            thumb=row.get("thumbnail", original.get("thumbnail", False)),
            pos=row["position"]
            if row.get("position") is not None
            else original.get("position") or 0,
            bridge_parent=row.get("bridge_parent_id"),
            created=str(original.get("created_at") or row.get("created_at") or "") or None,
        )
        counts["attached" if parent else "unassigned"] += 1
        inserted = await conn.scalar(
            text("""INSERT INTO managed_assets
            (asset_id,legacy_id,friendly_id,set_id,resource_id,original_resource_id,attachment_id,bridge_parent_id,
             title,label,reference_type,thumbnail,position,created_at)
            VALUES (:id,:legacy,:friendly,:sid,:rid,:rid,:attachment,
                :bridge_parent,:title,:label,:ref,:thumb,
             :pos,coalesce(cast(cast(:created AS text) AS timestamptz),now()))
            ON CONFLICT(legacy_id) DO NOTHING RETURNING asset_id"""),
            values,
        )
        if inserted:
            if parent:
                await conn.execute(
                    text("INSERT INTO asset_managed_resources VALUES(:rid) ON CONFLICT DO NOTHING"),
                    values,
                )
            await conn.execute(
                text("""INSERT INTO asset_versions
                (version_id,asset_id,filename,media_type,byte_count,width,height,checksums,
                 original_url,derivatives,integrity)
                     VALUES(:id,:id,:filename,:media,:size,:width,:height,
                 cast(:sums AS jsonb),:url,cast(:derivatives AS jsonb),:integrity)"""),
                dict(
                    id=asset_id,
                    filename=filename,
                    media=row.get("file_mime_type") or info.get("mime_type"),
                    url=url,
                    **{
                        k: row["file_" + k] if row.get("file_" + k) is not None else info.get(k)
                        for k in ("size", "width", "height")
                    },
                    derivatives=json.dumps(
                        {
                            name: link
                            for name, link in (original.get("derivatives") or {}).items()
                            if isinstance(link, str) and urlsplit(link).scheme in ("http", "https")
                        }
                    ),
                    sums=json.dumps(
                        {
                            k: v
                            for k in ("md5", "sha1", "sha512", "sha256")
                            if (v := row.get("file_" + k) or info.get(k))
                        }
                    ),
                    integrity="missing"
                    if not url or original.get("exists") is False
                    else "observed"
                    if original.get("exists")
                    else "unverified",
                ),
            )
            # A normalized link can also have an independent staff or Rails source.
            # Claim it only when the Rails export or accepted bridge payload proves ownership.
            if references[(parent, values["ref"], url)] > 1:
                problems.append([key, "ambiguous shared Distribution"])
            elif parent and values["ref"] and url:
                await conn.execute(
                    text("""UPDATE managed_assets a SET distribution_id=d.id
                    FROM resource_distributions d JOIN distribution_types t
                        ON t.id=d.distribution_type_id
                    LEFT JOIN alpha_bridge_state b ON b.resource_id=d.resource_id
                    WHERE a.asset_id=:id AND d.resource_id=:rid AND d.url=:url
                    AND (t.name=:ref OR t.distribution_uri=:ref)
                        AND d.import_distribution_id IS NULL
                    AND (:owned OR EXISTS (SELECT FROM
                        jsonb_array_elements(b.source_record->'assets') x
                        WHERE x->>'id'=:legacy AND x->'file'->>'url'=d.url))
                    AND NOT EXISTS (SELECT FROM
                        jsonb_array_elements(b.source_record->'document_distributions') x
                        WHERE x->>'url'=d.url)
                    AND NOT EXISTS (SELECT FROM
                        jsonb_array_elements(b.source_record->'document_downloads') x
                        WHERE coalesce(x->>'url',x->>'value')=d.url)"""),
                    {**values, "url": url, "owned": original.get("owns_reference") is True},
                )
            counts["adopted"] += 1
    counts["unresolved"] = len(
        {
            key
            for key, problem in problems
            if problem
            in {
                "unresolved or ambiguous parent/identity",
                "attached in Rails only",
                "duplicate Rails asset ID",
                "unassigned asset requires inbox Set",
                "invalid original URL",
            }
        }
    )
    return {
        "bridge_count": len(rows),
        "rails_count": len(rails) if rails is not None else None,
        "counts": dict(counts),
        "issues": problems,
    }


async def main(args):
    engine = get_engine()
    try:
        async with engine.connect() as conn:
            entries = (
                [json.loads(line) for line in args.rails.read_text().splitlines() if line]
                if args.rails
                else None
            )
            report = await adopt(conn, entries, args.inbox_set)
            if args.apply:
                await conn.commit()
            print(json.dumps(report, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rails", type=Path)
    parser.add_argument("--inbox-set")
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args()))
