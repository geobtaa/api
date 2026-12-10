# Caching Guide (Redis + HTTP Semantics)

This document explains how **response caching** works in the BTAA Geospatial API backend and how to **verify** it end-to-end.

The caching system is designed to be:

- **Fast**: serve hot endpoints from Redis.
- **Correct**: cache keys include request representation inputs; invalidation is tag-based.
- **Resilient**: protects against stampedes and supports stale serving on upstream errors.

---

## What is cached?

Caching is implemented as a decorator on selected endpoints:

- `/api/v1/search` (GET/POST), `/api/v1/search/facets/{facet_name}`, `/api/v1/suggest`
- `/api/v1/resources/{id}`, `/api/v1/resources/`, `/api/v1/resources/{id}/distributions`
- selected gazetteer endpoints

The decorator lives in:

- `backend/app/services/cache_service.py` (`cached_endpoint`)

Cached endpoint responses use Redis as the hot L1 cache and Postgres
`generated_api_responses` / `generated_api_response_tags` as a durable L2 cache.
On a Redis miss, the app can rehydrate Redis from Postgres before recomputing an
expensive endpoint response.

`/api/v1/search` also has a semantic response-core cache below the endpoint
response cache. It stores the expensive request-independent core (`meta`, search
`data`, and optional `included`) keyed by actual search inputs such as query,
page, sort, fields, facets, legacy `fq`, include/exclude filters, and advanced
query clauses. It intentionally excludes request URL noise such as cache-buster
params, callback, and pagination-link host details, then rebuilds request-specific
links for every caller. These entries are tagged as `search`, so the existing
search-cache clear workflow invalidates them.

Caching can be turned on/off globally via env.

### Redis response-record compression

Set `CACHE_REDIS_COMPRESSION_ENABLED=true` in the API process environment to
compress endpoint response records in Redis. Writing compressed records is
disabled by default; readers always accept both legacy JSON and the versioned
compressed format. Enable writes only after all processes sharing the cache
have compatible readers. Disabling writes still allows existing compressed
entries to be read until they expire.

Records of at least 4 KiB use zlib level 1 only when the encoded value saves at
least 10%. Records larger than 16 MiB remain uncompressed; decompression is
bounded to 16 MiB. Corrupt or unsupported records follow the normal durable
cache fallback. TTLs, tags, ETags, HTTP bodies, and durable PostgreSQL records
are unchanged. This setting does not compress visual assets or the generic
JSON cache used for resource representations.

Verify locally with a response larger than 4 KiB: compare its body and ETag
on the initial request and subsequent cache hit, inspect Redis `MEMORY USAGE`,
and compare request latency with compression enabled and disabled. Detailed
deployment and rollback procedures belong in the restricted operations docs.

---

## Enable caching

### Required environment variables

Set these in `.env` or local container env:

```text
ENDPOINT_CACHE=true

REDIS_HOST=redis
REDIS_PORT=6379
REDIS_PASSWORD=optional_password
REDIS_DB=0
```

### Docker Compose note

If you run the API via Docker Compose, ensure the `api` service passes `ENDPOINT_CACHE` through from `.env` (rather than hard-coding it), so local toggles like `ENDPOINT_CACHE=false` take effect after a container recreate.

### Useful debug/ops flags

```text
# Adds X-Cache headers (MISS/HIT/STALE/WAIT_HIT) so you can verify behavior quickly.
CACHE_DEBUG_HEADERS=true

# Logs structured-ish cache events to the app logger.
CACHE_LOG_EVENTS=true

# Optional: version the cache namespace (safe rollouts without manual purges).
CACHE_VERSION=v2
CACHE_APP_VERSION=2026-01-07

# Durable L2 response cache.
API_RESPONSE_DURABLE_CACHE_STORE=database

# Semantic search-result core cache below the endpoint cache.
SEARCH_RESULT_CACHE=true
SEARCH_RESULT_CACHE_TTL=3600
SEARCH_RESULT_CACHE_VERSION=v2
SEARCH_AGGREGATION_CACHE_VERSION=v2

# Live search diagnostics; not stored in endpoint response-cache records.
SEARCH_TIMING_HEADERS=true
```

---

## How the cache works (behavioral model)

### 1) Cache keying (correctness)

Cache keys are built from:

- **HTTP method**
- **URL path**
- **Normalized query string** (sorted, preserves duplicates and bracket notation; uses `request.scope["query_string"]`)
- **Selected request headers that affect representation**:
  - `Accept`
  - `Accept-Encoding`
- **Endpoint parameters** (function args excluding the `request` object)

This prevents collisions like:

- `?a=1&b=2` vs `?b=2&a=1`
- gzip vs identity encoding
- different `Accept` values

### 2) Two-level serving path

For public cached GET endpoints, the serving path is:

1. Try Redis L1.
2. If Redis misses, try durable Postgres L2.
3. If Postgres L2 hits, rehydrate Redis and return that response.
4. If both miss, compute the endpoint response, store Redis L1, store Postgres
   L2, and tag both.

The durable L2 rows use the same hard expiry as the Redis response records. They
are a rebuildable cache warehouse, not an archive.

Create or repair the durable response cache tables with:

```bash
make api-response-cache-init
```

Prune expired durable response rows with:

```bash
make api-response-cache-prune
```

Deployed pruning schedules and remote cache procedures are restricted operations
material.

### 3) Stored payloads (binary-safe)

We cache **the full response body bytes** plus minimal metadata:

- `status` (only 200 responses are cached)
- `headers` (filtered subset; excludes hop-by-hop and runtime headers)
- `etag` (weak ETag derived from body bytes)
- `soft_exp` and `hard_exp` timestamps

This avoids fragile “serialize a Response object” behavior.

### 4) TTL model: Soft TTL + Hard TTL

Each cached record has:

- **Soft TTL** (the endpoint’s configured TTL)
  - before soft TTL: **HIT**
  - after soft TTL: **STALE** (still served, but triggers refresh in background)
- **Hard TTL** (`CACHE_HARD_TTL_SECONDS`, default = `2 * ttl`)
  - after hard TTL: treated as a miss

### 5) Stampede protection (singleflight)

On a miss, the system attempts to acquire a per-key Redis lock:

- If lock is acquired, it recomputes once and stores the result.
- If lock is not acquired, it briefly waits (`CACHE_LOCK_WAIT_SECONDS`) for another worker to fill the cache, then serves that cached value if available.

### 6) stale-if-error

If refresh/recompute fails, the system can extend the **hard expiry** by `STALE_IF_ERROR_SECONDS` (bounded by `MAX_STALE_EXTENSION_SECONDS`) so clients still get responses during upstream outages.

---

## HTTP semantics: ETag + 304 + Cache-Control

Cached endpoints include:

- `ETag: W/"<sha256>"`
- `Cache-Control: public, max-age=0, s-maxage=<ttl>, stale-while-revalidate=<...>, stale-if-error=<...>`
- `Vary: Accept-Encoding, Accept`

If the client sends `If-None-Match: <etag>`, the API will return **304 Not Modified** (when served from cache).

---

## Asset endpoints (thumbnails + static maps)

This repo has two *image asset* families that are backed by Redis object caches and
durable database storage:

- Thumbnails: `GET /api/v1/thumbnails/{resource_id}`
- Static maps: `GET /api/v1/static-maps/{resource_id}`

Generated thumbnail/static-map bytes are persisted in `generated_visual_assets`;
resource-to-asset mappings are persisted in `generated_visual_asset_links`.
On a Redis miss, the API can recover the resource alias, serve the durable
asset, and rehydrate Redis. Redis is the hot serving layer; the database is the
durable fallback across cache churn, restarts, and deploys.
Set `VISUAL_ASSET_CACHE_TTL_SECONDS` to a positive lifetime in seconds.
An unset, invalid or nonpositive value uses the seven-day default.
The scheduled bridge inherits the same asset TTL as the web and worker when
priming changed resources. The setting applies on write. Existing keys retain
their previous expiry until rewritten.
Deployed TTL, memory, and eviction settings are restricted operations material.

Thumbnail lookup checks durable source mappings before queuing work. Older
URL-keyed captures can be converted on read when their exact historical v3 URL
hash proves the selected source, or their saved success state matches that source.
The exact-key path survives status updates from other captures and still requires
a thumbnail link for the same resource. Changing the selected source does not
reuse an unrelated old thumbnail; explicit invalidation removes eligible legacy
links as well as the current mapping. Publishing a capture retires only that
source's legacy links, preserving saved images belonging to other sources on the
same resource. Source discovery itself does not queue jobs
or overwrite capture state. Workers retain the original source identity while
normalizing the provider fetch URL separately.

When a thumbnail must be captured, the resource resolver returns a non-cacheable
fallback with `X-Thumbnail-Pending: true` and `Retry-After: 2`. Search list and
gallery cards read that header and retry with bounded backoff (up to 12 requests),
replacing the fallback without a page refresh. Permanent placeholders do not
poll. Existing immutable image URLs retain normal browser delivery; a failed
image falls back to the resource resolver. Requests and timers are canceled when
the card unmounts. Non-image responses (including HTTP 200 HTML gateway pages)
are retried within the same bound. The frontend proxy preserves these response headers.

### Best-practice semantics used here

- **Revalidation-style caching** on the image endpoints:
  - `ETag` + `If-None-Match` → `304 Not Modified`
  - `Cache-Control: public, max-age=0, s-maxage=...` with SWR / stale-if-error
  - This allows CDNs to cache aggressively, while ensuring clients don’t get pinned to stale/broken images when the Redis object TTL expires.

- **Priming for hot paths**:
  - `make prime-thumbnail-cache`, `make prime-static-map-cache`, and `make prime-visual-caches` generate assets ahead of user traffic.
  - Run `make resource-aux-init` before first local priming so `generated_visual_assets` and `generated_visual_asset_links` exist.
  - After a Redis reset, priming first tries to rehydrate from durable visual storage before regenerating remote thumbnails or static maps.
  - Full static-map priming defaults to durable assets/links plus small Redis aliases only. Use `PRIME_STATIC_MAP_HYDRATE_ASSETS=1` only for small hotsets when Redis DB 1 should hold the PNG bodies. Full-corpus static-map body hydration is refused unless `PRIME_ALLOW_FULL_HYDRATION=1` is also set.
  - Static-map and resource-class-icon priming also writes a latest-asset alias, letting hot gallery redirects skip the database and jump straight to the immutable `/static-map-assets/{hash}` URL.
  - Resource/search JSON only needs those immutable asset URLs, so resource representation generation rehydrates aliases from durable storage without pulling full static-map PNG bodies back into Redis.
  - Priming scripts default `VISUAL_ASSET_REDIS_LOADING_MAX_WAIT_SECONDS=900`, so if Redis restarts and reports `Redis is loading the dataset in memory`, the job waits and retries instead of counting thousands of transient cache operations as failed resources.
  - For large local catch-up runs on disk-constrained laptops, temporarily start Redis in in-memory mode with `REDIS_APPENDONLY=no` and `REDIS_SAVE=""`. The durable bytes and resource-to-asset links still land in Postgres, while Redis avoids building giant AOF/RDB files during the warm-up.
  - Deployed visual asset import/export procedures are restricted operations
    material.
  - Priming logs individual broken upstream assets without exiting nonzero, so a handful of bad provider images do not block the rest of the warming run. Use `python scripts/prime_thumbnail_cache.py --strict-failures` or `python scripts/prime_static_map_cache.py --strict-failures` when a diagnostic run should fail on any asset error.

- **Non-cacheable placeholders** for “not ready” states:
  - `GET /api/v1/resources/{id}/static-map` always returns an **image** (SVG placeholder while a background job generates the PNG), with `Cache-Control: no-store`.
  - Placeholders must be `no-store` so intermediate caches don’t pin “processing” responses.

---

## Tag-based invalidation (fast, safe)

Each cached response is indexed under one or more **tags** in Redis and durable
Postgres L2, for example:

- `search` (all search-related cached responses)
- `suggest`
- `resource` (all resource endpoints)
- `resource:<id>` (specific resource)
- `gazetteer`
- `facet:<facet_name>`
- `ns:<python_namespace_of_handler>` (fine-grained namespace tag)

### Cache refresh after metadata changes

Bridge imports invalidate resource representations and tagged endpoint responses
for every changed ID, including deleted records and missing related resources.
Before replaying cached URLs, the refresh checks which resource records still
exist. It skips detail and subresource URLs for missing records and continues to
rewarm search pages so their results reflect the deletion. The refresh statistics
record these skipped URLs as `skipped_missing`.

An expected missing record therefore does not prevent a successful import from
advancing its source checkpoint. HTTP errors for existing resources or search
pages still count as refresh failures and prevent checkpoint advancement.

### Admin purge endpoint (basic auth required)

There is an admin endpoint to purge caches:

- `POST /api/v1/admin/cache/purge`

Examples:

```bash
# Purge all search caches
curl -u "$ADMIN_USERNAME:$ADMIN_PASSWORD" \
  -X POST "http://localhost:8000/api/v1/admin/cache/purge" \
  -H "Content-Type: application/json" \
  -d '{"tags":["search"]}'

# Purge a specific resource
curl -u "$ADMIN_USERNAME:$ADMIN_PASSWORD" \
  -X POST "http://localhost:8000/api/v1/admin/cache/purge" \
  -H "Content-Type: application/json" \
  -d '{"tags":["resource:123-abc"]}'

# Emergency nuke (flush the Redis DB used by the app)
curl -u "$ADMIN_USERNAME:$ADMIN_PASSWORD" \
  -X POST "http://localhost:8000/api/v1/admin/cache/purge" \
  -H "Content-Type: application/json" \
  -d '{"flush_all":true}'
```

### Document/event-driven invalidation

When documents/resources are updated (or background tasks modify a resource), the code invalidates:

- `resource:<id>`
- `search` (coarse, because resource updates affect search results)

See:

- `backend/app/events/document_events.py`
- `backend/app/services/admin_service.py`

---

## End-to-end verification (copy/paste)

### 1) Confirm caching is enabled and headers are visible

Ensure:

```text
ENDPOINT_CACHE=true
CACHE_DEBUG_HEADERS=true
```

Then hit a cacheable endpoint twice:

```bash
curl -sD - -o /dev/null "http://localhost:8000/api/v1/search?q=test" | egrep -i 'x-cache|etag|cache-control|vary'
curl -sD - -o /dev/null "http://localhost:8000/api/v1/search?q=test" | egrep -i 'x-cache|etag|cache-control|vary'
```

Expected:

- First request: `X-Cache: MISS`
- Second request: `X-Cache: HIT` (or `STALE` if you’re past the soft TTL)

### 2) Verify query-string normalization (same params, different order)

```bash
curl -sD - -o /dev/null "http://localhost:8000/api/v1/search?a=1&b=2" | egrep -i 'x-cache'
curl -sD - -o /dev/null "http://localhost:8000/api/v1/search?b=2&a=1" | egrep -i 'x-cache'
```

The second request should be a HIT (same canonical key).

### 3) Verify 304 Not Modified (ETag)

```bash
ETAG=$(curl -sD - -o /dev/null "http://localhost:8000/api/v1/search?q=test" | awk -F': ' 'tolower($1)=="etag"{print $2}' | tr -d '\r')
curl -sD - -o /dev/null -H "If-None-Match: $ETAG" "http://localhost:8000/api/v1/search?q=test" | head
```

Expected: `HTTP/1.1 304 Not Modified`

### 4) Verify gzip + caching interop

Because the cache varies on `Accept-Encoding`, gzip and identity responses are keyed separately.

```bash
curl -sD - -o /dev/null -H "Accept-Encoding: gzip" "http://localhost:8000/api/v1/search?q=test" | egrep -i 'content-encoding|x-cache|etag|vary'
curl -sD - -o /dev/null -H "Accept-Encoding: gzip" "http://localhost:8000/api/v1/search?q=test" | egrep -i 'content-encoding|x-cache|etag|vary'
```

Expected:

- `Content-Encoding: gzip` (if gzip middleware is enabled)
- `X-Cache: MISS` then `HIT`

---

## Operational Tips

### Start conservative, then dial up

- Turn on caching only for public endpoints (already the case via decorators).
- Start with low TTLs on `/search` (e.g., 30–120s) and higher TTLs for stable resources.

### Safe cache rollouts

If you change the cache record format or want a clean slate:

- bump `CACHE_APP_VERSION` (recommended), or
- bump `CACHE_VERSION` (bigger hammer)

This avoids needing a live `flush_all`.

If search query semantics change, such as publication or suppression filters,
bump `SEARCH_RESULT_CACHE_VERSION` and `SEARCH_AGGREGATION_CACHE_VERSION` so
cached search totals and facet aggregations are not reused across the deploy.
For map/H3 semantics, also bump the frontend `MAP_H3_REQUEST_VERSION` and clear
the `map` cache tag if any older responses have already been cached.

### Troubleshooting checklist

- **No cache hits**:
  - confirm `ENDPOINT_CACHE=true`
  - verify Redis connectivity (`REDIS_HOST/PORT/PASSWORD/DB`)
  - set `CACHE_DEBUG_HEADERS=true` and watch `X-Cache`
- **Unexpected misses**:
  - check `Vary` inputs: `Accept`, `Accept-Encoding`
  - confirm query strings are identical after normalization
- **Redis latency**:
  - tune `REDIS_TIMEOUT_SECONDS`
  - keep Redis close to the API network-wise

### MapLibre Native static maps

Generated geometry and basemap variants are `native_geometry_v1` and
`native_basemap_v1`. Their signatures include geometry/camera, dimensions, style
URL, Native version, and `STATIC_MAP_RENDER_REVISION`. Bump the revision when
style content, source datasets, glyphs, or rendering settings change. Existing
immutable PNGs remain available; current aliases resolve only the new variants.
Database storage and public asset routes retain their existing contracts.

Local Compose includes a private Ubuntu software renderer. Run
`make native-map-start` to build/start it and `make native-map-test` for its camera
tests. Python requests the private `/render` endpoint; clients cannot supply
style or remote-source URLs. Requests have dimension, byte, download, concurrency,
and time limits. Busy responses receive bounded retries. PNG signature,
dimensions, and integrity are validated before durable publication.

No raster-provider fallback is used. Renderer failures leave successful assets
intact. Campus maps retain content hashes and use cache aliases without creating
fake resource rows. Local regeneration uses the existing primer workflows.
Deployment configuration belongs in restricted operations documentation.

## S3 delivery for thumbnails and static maps

In S3 mode the API and render workers store content-addressed renditions under the bucket’s `visuals/` prefix. PostgreSQL keeps the public hash, resource and source mappings, media type, byte count and S3 object key. Existing public thumbnail and static map URLs resolve to the same images. The browser follows a redirect to fetch the bytes directly from S3 or the configured public image origin. This includes static basemaps, geometry overlays, institution maps, resource-class icons and pending thumbnails. The image origin needs browser GET access for search gallery previews. Private GEOMG inbox originals use a separate prefix and authorization path. Signed delivery works with a private bucket. When using a public image origin, limit its access to the `visuals/` prefix.

To rehearse with a local database and an S3-compatible bucket:

1. Run `make resource-aux-init` with the local database selected. Set `VISUAL_ASSET_BUCKET` (or `ASSET_BUCKET`) and, for a local S3 emulator, `VISUAL_ASSET_S3_ENDPOINT`. For containerized local storage, `VISUAL_ASSET_S3_BROWSER_ENDPOINT` can supply a different hostname for browser-signed URLs. The application uses the SDK credential chain.
2. From `backend/`, run `PYTHONPATH=. python -m scripts.migrate_visual_assets_s3` to count rows, object pointers and bytes held in PostgreSQL. Run the same command with `--mode copy` to copy missing objects and check each object’s bytes and media type before saving its pointer. The copy can be interrupted and resumed. Old database writers invalidate a pointer when they replace its bytes.
3. Select `VISUAL_ASSET_DURABLE_STORE=s3` on readers and writers. New renditions have an S3 key and a null database body. By default delivery uses an expiring S3 URL. `VISUAL_ASSET_PUBLIC_BASE` can select a browser-accessible public image origin instead. Check both thumbnail and static-map URLs, including an old hash, a new image and a pending fallback.
4. With every writer switched and copy reconciliation complete, `--mode retire` verifies each existing object again before it clears the corresponding database body. A failed verification leaves that row intact. Run status again to compare counts and remaining database bytes. PostgreSQL can reuse the released space. Returning space to the filesystem is a separate database maintenance decision.

Keep the production bucket configuration, verification evidence and disk-reclamation procedure in restricted operations documentation.
