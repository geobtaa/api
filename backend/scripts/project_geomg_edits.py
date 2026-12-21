"""Deliver committed GEOMG versions through the existing search and cache services."""

import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy import text

from app.elasticsearch.client import es
from app.geomg import geomg_v2_enabled
from app.services.bridge_sync.cache_refresh import refresh_cache_for_changed_resources
from app.services.bridge_sync.search_index import index_changed_resources
from app.services.relationship_sync import sync_relationships_for_resource_ids
from app.services.sitemap_service import invalidate_sitemap
from db.database import database

logger = logging.getLogger(__name__)

# Bound the time before the worker looks for interactive edits again.
BULK_BATCH_SIZE = 8
VERIFY_CONCURRENCY = 2

_CLAIM_SQL = """
WITH claim AS (
    SELECT p.resource_id, p.resource_version, r.publication_state, r.gbl_suppressed_b, r.deleted_at,
           p.staff_edit,
           p.created_at > CAST(:baseline_end AS timestamptz) AS after_baseline
    FROM public.resource_projection_requests p
    JOIN public.resources r ON r.id=p.resource_id AND r.lock_version=p.resource_version
    WHERE p.visible_at IS NULL AND p.next_attempt_at<=now() {priority_filter}
    ORDER BY p.staff_edit DESC, {baseline_priority}
             p.next_attempt_at,p.created_at LIMIT {limit} FOR UPDATE OF p SKIP LOCKED
)
UPDATE public.resource_projection_requests p SET next_attempt_at=now()+interval '5 minutes'
FROM claim WHERE p.resource_id=claim.resource_id
AND p.resource_version=claim.resource_version
RETURNING claim.*,p.next_attempt_at AS lease
"""


def claim_next_projection(baseline_end, *, more_of_priority=None):
    # An absent cutoff must keep the index ordering even with a generic prepared plan.
    priority = "(p.created_at > CAST(:baseline_end AS timestamptz)) DESC," if baseline_end else ""
    query = _CLAIM_SQL.format(
        baseline_priority=priority,
        priority_filter=("" if more_of_priority is None else "AND p.staff_edit = :staff_priority"),
        limit=1 if more_of_priority is None else BULK_BATCH_SIZE - 1,
    )
    claim = text(query).bindparams(baseline_end=baseline_end)
    if more_of_priority is not None:
        claim = claim.bindparams(staff_priority=more_of_priority)
    return claim


async def visible(client, resource_id, version, *, listed, accessible, require_noindex=False):
    # Both reads verify the same committed version after indexing and cache invalidation.
    async with asyncio.TaskGroup() as checks:
        detail_check = checks.create_task(
            client.get("/api/v1/resources/" + quote(resource_id, safe=""))
        )
        search_check = checks.create_task(
            client.post(
                "/api/v1/search",
                json={
                    "adv_q": [{"op": "AND", "f": "id", "q": resource_id}],
                    "per_page": 10,
                },
            )
        )
    detail, search = detail_check.result(), search_check.result()
    search.raise_for_status()

    def current(record):
        return (
            record.get("id") == resource_id
            and record.get("meta", {}).get("catalogVersion") == version
        )

    hits = search.json()["data"]
    if accessible:
        detail.raise_for_status()
        if require_noindex and "noindex" not in detail.headers.get("X-Robots-Tag", ""):
            return False
        if not current(detail.json()["data"]):
            return False
    elif detail.status_code != 404:
        return False
    if not listed and any(hit.get("id") == resource_id for hit in hits):
        return False
    if not accessible:
        return True
    indexed = await es.get(
        index=os.environ["ELASTICSEARCH_INDEX"], id=resource_id, source_includes=["lock_version"]
    )
    return indexed["_source"].get("lock_version") == version and (
        not listed or any(current(hit) for hit in hits)
    )


def geomg_api_headers(origin):
    """Authenticate every queue verification against the configured internal API."""
    if origin not in {"http://geospatial-api-alpha:8000", "http://geospatial-api-alpha-v2:8000"}:
        raise ValueError("Unexpected GEOMG API origin")
    key = os.getenv("GEOMG_API_KEY") or Path("/run/secrets/geomg/api_key").read_text().strip()
    if not key:
        raise ValueError("GEOMG API key is empty")
    return {"X-API-Key": key, "X-BTAA-Client-Name": "GEOMG"}


async def prepare_records(rows):
    ids = [row["resource_id"] for row in rows]
    try:
        async with database.transaction():
            await sync_relationships_for_resource_ids(ids)
        index = await index_changed_resources(ids)
        if not index.get("enabled") or index.get("errors"):
            return False
        cache = await refresh_cache_for_changed_resources(
            ids,
            rewarm=False,
            warm_generated_assets=False,
            representation_version=os.environ["RESOURCE_REPRESENTATION_CACHE_VERSION"],
        )
        return bool(cache.get("enabled") and not cache.get("errors"))
    except Exception:
        logger.exception("GEOMG preparation failed for %d records", len(ids))
        return False


async def finish_record(client, row, prepared):
    rid, version = row["resource_id"], row["resource_version"]
    delivered = False
    if prepared:
        state = row["publication_state"]
        current = row["deleted_at"] is None
        listed = current and state == "published" and not row["gbl_suppressed_b"]
        accessible = current and (
            state == "published"
            or (state in ("draft", "unpublished") and not row["gbl_suppressed_b"])
        )
        try:
            delivered = await visible(
                client,
                rid,
                version,
                listed=listed,
                accessible=accessible,
                require_noindex=state in ("draft", "unpublished"),
            )
        except Exception:
            logger.exception("GEOMG verification failed for resource %s version %s", rid, version)
    await database.execute(
        text("""
        UPDATE public.resource_projection_requests p
        SET visible_at=CASE WHEN :delivered THEN clock_timestamp() ELSE NULL END,
            next_attempt_at=now()+interval '30 seconds'
        FROM public.resources r WHERE p.resource_id=:rid AND p.resource_version=:version
        AND r.id=p.resource_id AND r.lock_version=p.resource_version AND p.next_attempt_at=:lease
    """).bindparams(delivered=delivered, rid=rid, version=version, lease=row["lease"])
    )


async def deliver_one(client, baseline_end=None):
    """Process ready requests of one priority without waiting for a batch to fill."""
    first = await database.fetch_one(claim_next_projection(baseline_end))
    if not first:
        return False
    rows = [first]
    rows.extend(
        await database.fetch_all(
            claim_next_projection(baseline_end, more_of_priority=first["staff_edit"])
        )
    )
    # Publishing and withdrawing both change the set of URLs in the sitemap.
    await invalidate_sitemap()
    prepared = await prepare_records(rows)
    if not prepared and len(rows) > 1:
        # Isolate a bad document instead of retrying healthy neighbors indefinitely.
        for row in rows:
            await finish_record(client, row, await prepare_records([row]))
    else:
        for start in range(0, len(rows), VERIFY_CONCURRENCY):
            async with asyncio.TaskGroup() as checks:
                for row in rows[start : start + VERIFY_CONCURRENCY]:
                    checks.create_task(finish_record(client, row, prepared))
    return True


async def main():
    if not geomg_v2_enabled():
        raise RuntimeError("GEOMG projection requires the dev2 candidate catalog")
    if not os.environ.get("ELASTICSEARCH_INDEX", "").startswith("geomg_alpha_"):
        raise RuntimeError("Candidate index required")
    await database.connect()
    if not await database.fetch_val("SELECT EXISTS(SELECT FROM public.alpha_catalog_seed)"):
        raise RuntimeError("The unified catalog migration must complete first")
    try:
        origin = os.environ["GEOMG_CANDIDATE_API_ORIGIN"]
        cutoff = os.getenv("GEOMG_PROJECTION_BASELINE_END")
        baseline_end = datetime.fromisoformat(cutoff) if cutoff else None
        if baseline_end is not None and baseline_end.tzinfo is None:
            raise ValueError("GEOMG_PROJECTION_BASELINE_END requires a timezone")
        async with httpx.AsyncClient(
            base_url=origin, headers=geomg_api_headers(origin), timeout=20
        ) as client:
            while True:
                if not await deliver_one(client, baseline_end):
                    await asyncio.sleep(1)
    finally:
        await database.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
