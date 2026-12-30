# GEOMG asset management

Open **Assets** in GEOMG to search by filename, title, GEOMG or Rails identifier, parent Resource ID, or UTC creation date in YYYY-MM-DD form. Gallery and List show direct links to each original file and its Resource. Small web images and available derivatives preview inline. For other formats, a labeled Resource preview provides context when the parent has a thumbnail. **Details** opens identifiers, integrity information for read-only files. The Resource editor’s **Assets** section shows its ordered attachments. Details include the original file, available derivatives, label, type, position, thumbnail selection and integrity evidence. Staff can compare an adopted asset with Rails using its legacy ID and original URL.

The inventory includes current Kithe Bridge attachments before adoption. Staff can inspect and search these rows within their Resource scope. A bridge refresh updates what appears here. A file key and editing actions become available through GEOMG ownership and the site’s upload settings.

## Reconcile the local inventory

Apply the GEOMG admin schema with `make backend-migrate` from `admin/`. Inventory reads use the same staff Resource permissions and Set scope as association reads.

Run `admin/scripts/export_rails_asset_inventory.rb` with the Rails runner in the source GeoBlacklight Admin checkout and save the JSON Lines output to a private local file. The export includes unassigned assets, original filenames, Shrine metadata, derivatives and object-existence evidence. Supply the reviewed managing Set for the unassigned files. When ownership varies, add the reviewed `set_id` to each unassigned JSON Lines record. It takes precedence over the command-line default. Running adoption against the complete export on the first pass preserves file-version evidence.

From `admin/backend/`, preview adoption against the local GEOMG database:

```sh
uv run python -m app.assets.inventory --rails inventory.jsonl --inbox-set local-pilot
```

Inspect the attached, unassigned and unresolved counts along with the individual discrepancies. Missing objects retain their inventory entry and integrity status. A missing target Resource, a duplicate identity or an ambiguous parent needs reconciliation with the source. Repeat with `--apply` to commit. Both modes leave the original objects in place. GEOMG restricts inventory access by Set. An adopted original retains the storage permissions of its Rails URL. Stable IDs, immutable file versions and attachment ownership preserve accepted inventory across repeated runs.

## Manage files

**Add asset** opens a private inbox upload. **My inbox** is the default. Only the uploader can see files there until attachment. Choosing a Set inbox makes the files available to staff with access to that Set. Drag files onto the dashed drop area or select **Choose files**. The picker shows the effective per-file limit from the upload API and reports oversized files before transfer. Review the selected names and sizes, remove any unwanted files, then select **Upload**. The form shows progress and supports cancellation. The client calculates SHA-256 and sends each file directly to a size-constrained S3 staging location. GEOMG verifies the byte count and checksum and scans the contents with ClamAV. It records a detected media type when available. A failed file stays in the selection for retry while other files continue. The browser polls the upload reservation while inspection runs. A retry can resume verification after a worker restart. Scanner failures are reported before attachment. The accepted file key identifies the upload throughout its lifetime, even when several filenames match.

**Upload to this Resource** accepts the same files and uses the Resource ID to resolve staff access and the staging inbox. Staff can open a Resource’s Assets section and follow **View and manage Resource assets** to upload. GEOMG attaches the files after verification. If attachment fails, the accepted file remains in the managing Set’s inbox or, for a standalone Resource, in **My inbox**. Staff can use **Manage** to change title, display label, reference type, thumbnail selection or parent. Clearing the parent returns the file to the Set inbox or, for a standalone Resource, to your own inbox. Choose **Delete asset** and then **Confirm deletion** to remove a file. Uploaded originals have a stable public download route which checks the current attachment, publication state and public access rights before issuing a short-lived object URL.

The catalog staff role includes `assets:manage` for new and existing logins. Staff can use personal inboxes and upload to any Resource they can edit. Explicit staff Set limits still apply. A suppressed Resource or a retired or deleted managing Set does not prevent attachment. Deleted Sets are omitted from the inbox picker. Both parents must be editable for a move. Published edits also require `resources:edit-published`. A published Resource’s revision, Activity and projection request commit with its attachment changes. GEOMG preserves independent Distributions when reconciling an asset-owned reference.

Set `ASSET_SCAN_TIMEOUT_SECONDS` above the scanner’s archive time budget when allowing large datasets. For local development, configure `ASSET_BUCKET`, `ASSET_MAX_BYTES`, `ASSET_CLAMD_HOST` and `ASSET_DELIVERY_BASE`. The delivery base is the externally reachable GEOMG route ending in `/api/v1/asset-files`, including the mount prefix when present. The optional `ASSET_S3_PREFIX` keeps staging files, originals and previews under a private object-key prefix. Each reservation retains its prefix through retries and cleanup. Existing objects retain their recorded keys. An S3-compatible local service can use `ASSET_S3_ENDPOINT` and a separate browser-reachable `ASSET_S3_BROWSER_ENDPOINT`. The browser needs CORS for the signed upload form. The single-file POST limit is 5 GiB. Run `uv run python -m app.assets.cleanup` to expire abandoned reservations and staging bytes. Accepted inbox files persist until staff act on them. Removal withdraws access immediately. When an approved retention period is configured with `ASSET_REMOVAL_RETENTION_DAYS`, cleanup deletes removed GEOMG originals and previews after that period. It preserves immutable version history and leaves adopted Rails objects at their source.

## Geographic data and previews

Staff can upload cloud-optimized GeoTIFFs, GeoPackages, PMTiles, spatial databases, metadata XML, archives and other research files. The upload limit applies to file bytes. Media type detection provides descriptive information and can fall back to a generic binary type.

For supported images up to 40 million pixels, GEOMG attempts to make a small PNG. A large raster, unfamiliar encoding or failed thumbnail does not prevent storage or download of a verified original. GEOMG serves originals as attachments. Only generated previews are served inline by the upload service.

## Apply a manifest

Upload files to the inbox and copy their file keys. In **Batch upload by manifest**, choose a CSV or paste rows. The header is:

```csv
file_key,resource_id,reference_type,display_label
```

The `display_label` column is optional. Use a controlled reference type such as `download`. Preview checks access to each inbox file and target Resource and records their revisions. Confirm ready rows and correct the excluded rows separately. Confirmation groups work by managing Set and queues standalone Resources together. The worker rechecks access and revisions, including earlier successful rows for the same Resource. The batch view reports results in CSV order. Retrying unsuccessful rows creates a fresh preview. Replaying the original confirmation returns the existing receipt.

A running worker picks up confirmed batches automatically. It uses the file keys of verified inbox assets and needs no object-storage credentials for attachment.

For local execution, enable `ASSET_MANIFEST_ENABLED=true` on the API and worker and run `make backend-worker` from `admin/`. Use the same delivery settings for both. Catalog staff can submit attachments and download their own results within their access scope. These actions require no general job management permissions.

## Operations

Keep storage, scanner, retention and deployment settings in the restricted operations documentation.

## Published asset reads

The delivery route checks publication, access, suppression, removal and file
integrity for every request. Ordinary downloads redirect to a signed URL.
For PMTiles and other random-access formats, send one HTTP byte range per
request. The stable URL redirects to a same-origin path containing the
byte offsets. The target repeats access checks and streams the requested
bytes with status 206,
`Content-Range` and `Content-Length`. Invalid, unsatisfiable and multipart
ranges receive status 416 with the file size in `Content-Range`.
