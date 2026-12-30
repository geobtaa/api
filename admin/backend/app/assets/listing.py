"""Combine managed files and live, read-only Kithe attachments for staff inventory."""

from sqlalchemy import text

from app.assets import service

BRIDGE_FILENAME = """coalesce((SELECT e->'file'->'metadata'->>'filename' FROM alpha_bridge_state s
                    CROSS JOIN LATERAL jsonb_array_elements(s.source_record->'assets') e
                    WHERE s.resource_id=b.resource_id AND e->>'id'=b.bridge_asset_id LIMIT 1),
                  substring(split_part(split_part(b.file_url,'?',1),'#',1) from '[^/]+$'),
                  nullif(b.title,''), b.bridge_asset_id)"""

# Only page-sized IDs reach the version, source JSON and preview lookups below.
FILES = f"""
  SELECT a.asset_id, v.version_id, NULL::bigint AS bridge_row_id, a.attachment_id,
         a.legacy_id, a.friendly_id, a.resource_id, a.set_id, a.title, v.filename, a.label,
         a.reference_type, a.thumbnail, a.position, a.revision, a.created_at,
         v.media_type, v.original_url, v.byte_count, v.width, v.height, v.derivatives,
         v.checksums, v.integrity, (v.preview_key IS NOT NULL) AS has_preview
    FROM page_keys p JOIN managed_assets a ON a.asset_id=p.asset_id
    JOIN asset_versions v ON v.asset_id=a.asset_id AND v.version_number=1
   WHERE NOT a.removed
  UNION ALL
  SELECT NULL::uuid, NULL::uuid, b.id, b.id, b.bridge_asset_id, b.friendlier_id, b.resource_id,
         NULL::text, coalesce(nullif(b.title,''), b.bridge_asset_id),
         {BRIDGE_FILENAME},
         b.label, b.dct_references_uri_key, b.thumbnail, b.position, 0,
         b.created_at AT TIME ZONE 'UTC', b.file_mime_type, b.file_url, b.file_size, b.file_width,
         b.file_height, '{{}}'::jsonb, jsonb_strip_nulls(jsonb_build_object(
           'md5', b.file_md5, 'sha1', b.file_sha1, 'sha512', b.file_sha512)),
         CASE WHEN nullif(b.file_url,'') IS NULL THEN 'missing' ELSE 'unverified' END, false
    FROM page_keys p JOIN resource_assets b ON p.asset_id IS NULL AND b.id=p.attachment_id
"""

BRIDGE_VISIBLE = """
    FROM resource_assets b
   WHERE b.bridge_asset_id IS NOT NULL
     AND NOT EXISTS (SELECT FROM managed_assets m WHERE m.legacy_id=b.bridge_asset_id)
     AND NOT EXISTS (SELECT FROM managed_assets m WHERE m.attachment_id=b.id)
"""


async def page(conn, actor, q, rid, inbox, offset, limit):
    access = service.scope(actor)
    where = ["(a.resource_id IS NULL OR r.id IS NOT NULL)", "r.deleted_at IS NULL"]
    where.append(service.INBOX_OWNER)
    # A global reader with intake access can see both assigned and unassigned
    # Resources. Personal inbox files still require an owner match.
    if not (access["global"] and access["intake"]):
        where.append(service.SCOPE)
    params = {**access, "limit": limit, "offset": offset}
    managed_search = bridge_search = ""
    if q:
        managed_search = ",a.legacy_id,a.friendly_id,a.title,v.filename"
        bridge_search = (
            ",b.bridge_asset_id,b.friendlier_id,coalesce(nullif(b.title,''),b.bridge_asset_id),"
            + BRIDGE_FILENAME
        )
        where.append("""(a.asset_id::text=:q OR a.legacy_id=:q OR a.friendly_id=:q OR
            a.resource_id=:q OR strpos(lower(a.title),lower(:q))>0 OR
            to_char(a.created_at AT TIME ZONE 'UTC','YYYY-MM-DD')=:q OR
            strpos(lower(a.filename),lower(:q))>0)""")
        params["q"] = q
    if rid is not None:
        where.append("a.resource_id=:rid")
        params["rid"] = rid
    if inbox:
        where.append("a.resource_id IS NULL")
    ordering = (
        "a.position,a.attachment_id,a.asset_id"
        if rid
        else "a.created_at DESC,a.asset_id,a.attachment_id"
    )
    sql = f"""
        WITH visible AS MATERIALIZED (
          SELECT a.asset_id,a.attachment_id,a.created_at,a.position
          FROM (
            SELECT a.asset_id,a.attachment_id,a.created_at,a.position,a.resource_id,a.set_id,
                   a.inbox_owner_id
                   {managed_search}
              FROM managed_assets a JOIN asset_versions v ON v.asset_id=a.asset_id
               AND v.version_number=1 WHERE NOT a.removed
            UNION ALL
            SELECT NULL::uuid,b.id,b.created_at AT TIME ZONE 'UTC',b.position,
                   b.resource_id,NULL::text,NULL::uuid
                   {bridge_search}
            {BRIDGE_VISIBLE}
          ) a LEFT JOIN resources r ON r.id=a.resource_id
          WHERE {" AND ".join(where)}
        ), page_keys AS MATERIALIZED (
          SELECT * FROM visible a ORDER BY {ordering} LIMIT :limit OFFSET :offset
        ), files AS ({FILES})
        SELECT totals.total,a.*,r.dct_title_s AS resource_title,
          CASE WHEN a.resource_id IS NULL THEN a.set_id ELSE r.set_id END AS current_set,
          CASE WHEN NOT a.has_preview AND NOT a.thumbnail THEN (
            SELECT t.file_url FROM resource_assets t
            WHERE t.resource_id=a.resource_id AND t.thumbnail
              AND t.id IS DISTINCT FROM a.attachment_id AND t.file_url IS NOT NULL
              AND t.file_mime_type IN ('image/jpeg','image/png','image/webp','image/avif')
              AND t.file_size BETWEEN 1 AND 4194304
            ORDER BY t.position,t.id LIMIT 1
          ) END AS resource_thumbnail_url
        FROM (SELECT count(*) AS total FROM visible) totals
        LEFT JOIN files a ON true LEFT JOIN resources r ON r.id=a.resource_id
        ORDER BY {ordering}
    """
    rows = (await conn.execute(text(sql), params)).mappings().all()
    return {
        "items": [
            {**row, "set_id": row["current_set"]}
            for row in rows
            if row["version_id"] is not None or row["bridge_row_id"] is not None
        ],
        "total": rows[0]["total"],
        "offset": offset,
        "limit": limit,
    }
