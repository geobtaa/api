# GEOMG Admin

GEOMG is the staff catalog editor for the BTAA Geospatial API. A Resource can stand alone or belong to one managing Set. For assigned Resources the Set determines the Source and staff editing scope. Set assignment is optional and can change without changing the Resource ID. See the collection management principles in [AGENTS.md](../AGENTS.md) for which checks GEOMG enforces. Confirmed published edits commit the metadata, Activity entry and search refresh request in the same PostgreSQL transaction.

On dev2, confirmation waits briefly for search and detail to serve the saved revision. The editor shows **Live on dev2** once both reads succeed. If indexing takes longer, it shows **Saved · updating dev2** and checks again automatically. Staff can then open the Geoportal search results and record page to see the change.

Dev2 uses the private Kithe Bridge for the one-time baseline and watermark catch-up. The regular dev2 release omits the Bridge scheduler, public sync endpoints, and ingestion credential. The operator enables the private receiver during cutover with `GEOMG_CUTOVER_BRIDGE=true`. Staff retain access to authorized review evidence.

After a verified full reindex, operators can set `GEOMG_PROJECTION_BASELINE_END` to the timezone-qualified timestamp of the quiescent catalog snapshot. The projector serves staff edits first, followed by later feed changes. Older requests continue through normal verification.

## Resource publication

Check a search result and open **Actions**. Under **Publication State**,
choose **Publish**, **Unpublish** or **Set as Draft**. In the Resource editor, choose
a state from the **Publication state** dropdown above the metadata tabs.
Individual changes apply immediately. For multiple checked rows, all search
matches, a Source or a Set, review the scope and affected count before
confirming. Cancel or press Escape to keep your selection. Only Published appears in ordinary
Geoportal search and the sitemap. Draft and Unpublished Resources remain
available by direct link and exact import ID. These pages request no indexing.
**Updating the Geoportal** indicates a pending search and detail refresh.
Choose **View in Geoportal** beside the Resource ID to open the saved page
in a new tab in any publication state.

Source and Set pages show the publication counts of their managed Resources.
On the Resources page, check multiple rows or use **Select all … matches**
to target the full search across pages. Check the selected count beside
**Actions** before choosing a command. **Bulk edit history** in the
header opens previous metadata edits and previews.

Publishing checks required descriptive metadata. Bulk publication publishes the
complete Resources and lists what the others are missing. Staff may correct published
legacy records with missing fields if they preserve every populated required
field. They can also unpublish those records before correcting them.

See [Resource publication](../docs/backend/geomg_publication.md) for eligibility,
required fields and the staff API.

To bring back a retired Resource, choose **Restore to Draft** on its detail
page or under **Actions** in Resources. Sets and Sources offer the same
action. Review the count before confirming. Only retired Resources change.
Restored drafts become accessible again by direct link and stay out of
ordinary Geoportal search.

## Bulk metadata edits

Select Resources, choose **Actions → Edit metadata**, and add one or
more fields. For a list such as Subjects or Index years, choose **Replace all
values**, **Append values**, **Remove matching values**, or **Clear all values**.
Use **Preview changes** to review each Resource before confirming. Published
Resources stay published and their changes appear on the Geoportal.

See [Bulk metadata edits](../docs/backend/geomg_publication.md#bulk-metadata-edits)
for matching rules, permissions, and reversals.

## Source catalog

Staff can create a Source with a title before it has any Sets or Resources.
GEOMG assigns the ID and timestamps. The detail editor supports code, organization,
BTAA contributor, description, platform, landing page, status, content type,
geographic scope, and staff-only notes. New and existing Sources default to active.
The editor gets status and contributor choices from the staff API.

Enter one content type or geographic scope per line. GEOMG stores each as a
PostgreSQL text array and uses JSON arrays in catalog CSV cells, so values can
contain commas. Empty lists export as blank cells. Inventory CSV imports
preserve existing IDs. For Source and Set updates, include the ID and the
columns to change. An optional `lock_version` detects changes since export.
GEOMG always checks for edits made after preview. Staff can search by title, ID, current code, or legacy code.

## Set catalog

New Sets start active. Staff can edit the current code, scope, endpoint, catalog
workflow, review and harvest intervals, tags, and Set notes. The original code
is searchable and appears read-only in the editor. Sets without a catalog workflow
display their historical workflow label. Use the state actions to deactivate,
retire, restore, or activate a Set. GEOMG shows the effect first and asks for no
written reason. Restoration returns the Set to inactive. Choosing or clearing a
representative Resource saves directly. Any accessible Resource can represent
a Set, including a standalone Resource. This never reassigns the Resource.
Staff can correct a retired Set's metadata and representative without restoring
it. Retirement preserves existing tasks and allows queued work to finish.
Activity records every change.

The Set detail and browse pages show the latest Activity Log date for any entry,
the latest review date, and the latest harvest date. An empty date means the Set
has no matching entry. Editing or deleting an entry recalculates the dates.

On `GET /api/v1/admin/sets`, use `q` to search by title, ID, code, or legacy
code. Use `tag` for an exact tag and `source_id` for an exact Source. Each of
`last_activity`, `last_reviewed`, and `last_harvested` accepts inclusive
`_from` and `_to` date bounds. Sort by any of these dates, `title`, `code`,
`status`, or `updated_at`, with `direction=asc` or `desc`. Missing dates sort
last, and Set ID breaks ties. The default lists active and inactive Sets.
`status=all` includes retired Sets for staff with `sets:retired-read`.

Set catalog CSV leaves the cell blank for a Set without tags. Otherwise it
stores tags as a JSON array in one cell. For example,
`["maps, county","a|b"]` contains two tags. Leading and trailing whitespace,
empty tags, and duplicates are removed, preserving first-seen order. A Set can
have up to 50 tags of 128 characters each. Use a blank `tags` cell with
`tags__clear=true` to clear the list on update. The Activity Log CSV below
imports dated events using the Set ID.

The staff API and Set CSV use `set_notes` for Set notes (up to 10,000 characters).
On update, a blank cell keeps the saved notes. To remove them, leave the cell
blank and set `set_notes__clear` to `true`. For older Set spreadsheets, rename
`admin_notes` and `admin_notes__clear` to `set_notes` and `set_notes__clear`.
Source spreadsheets still use `admin_notes`.

Revision `set_notes_01` renames the Set column in place. Both upgrade and
downgrade preserve the text. Retrying a previously saved request with its
original key returns the recorded notes under `set_notes`.

Revision `set_metadata_01` preserves former Set descriptions in staff notes.
Downgrade keeps those notes, restores an empty description field, and joins
tags with pipes. The old tag format cannot distinguish embedded pipes and
has a 2,000-character limit. Retrying a pre-migration request with its original
key returns the saved Set version and historical tags. Activity dates are null
on those receipts because they were absent from the recorded response.

## Catalog deletion

On a Source, Set, or Resource detail page, choose **Delete**. To delete a batch,
select records on the browse page and choose **Delete selected**. On Resources,
**Select all … matches** includes every page. Review the full count before
confirming. If a selected Resource changes, make a fresh selection. For Sources
and Sets, GEOMG counts the affected Sets and Resources before confirmation.
The confirmation names the record on detail pages. When related records exist
and staff have permission, an unchecked **Also delete** option shows their
counts. Leave it unchecked to delete only the selection. Related records keep their IDs,
metadata, and ownership links and remain accessible. The cascade option also
deletes the owned descendants, including Resources below a previously deleted
Set. A Set representative owned by another Set is outside the cascade.
The confirmation identifies Sets with open Tasks. Deleting those Sets hides
the Tasks while preserving their history. A Source-only deletion keeps those Sets and Tasks accessible.
Resources can be reassigned from a deleted Set, including a retired Set, with
the editor **Set** field, **Actions → Change Set** or CSV (see
[GEOMG publication](../docs/backend/geomg_publication.md)). Staff
with asset write access can still attach or remove files in its private inbox.

GEOMG records one timezone-aware `deleted_at` timestamp for the operation.
Deleted IDs stay reserved. Published Resources are unpublished and queued for
removal from public search and detail pages. A parent-only confirmation checks the selected records and
the displayed counts. A cascade also checks each descendant’s version.

Staff need the read and delete grants for each record type they delete
(`sources:delete`, `sets:delete`, `resources:delete`), or global administrator
access with the corresponding read grants. Source deletion requires global
Set scope. Set and Resource selections respect the user's scope.

## Workflow catalog

All catalog staff can browse **Workflows** and draft, edit and activate a
workflow on an accessible active Set. Administrators can also create a shared
catalog entry or edit its label, description and acquisition mode. The ID is permanent. The Set editor displays the current
catalog label and saves the ID, so editing a catalog entry updates what staff
see for every linked Set. A workflow can be deleted after all Set and legacy
Lifecycle references have been removed.

Catalog management requires a staff account with global Set scope and either
`workflow-catalog:manage` or the administrator grant `identity:manage`.
Staff with `sets:read` can use the existing dropdown.

Workflow catalog writes require an `Idempotency-Key`. Reuse that key when
retrying the same submission to receive its original result. For edits and
deletions, include the `edit_token` from the management listing or the last
successful save. A stale token returns HTTP 409 so staff can review the
current entry before trying again.

## Local development

From this directory, copy `.env.example` to `.env` and run `docker compose up --build`. The UI listens on port 3000 and the API on port 8000. Run `make backend-migrate` against the local GEOMG development database to initialize the administrative tables. Local PostgreSQL, Python 3.14 with uv, and Node.js 24 are used for development and testing.

Run `make install`, `make check`, and `npm --prefix frontend run build` to install dependencies, check the app and build the UI. Backend integration tests use a disposable PostgreSQL database. Run `make fixtures-check` to verify the Geoportal test corpus.

For a separate local Geoportal, set `VITE_GEOPORTAL_BASE_URL` to its frontend
URL when starting Vite or building GEOMG. By default, a mounted GEOMG links to
the same site's Geoportal and a standalone GEOMG links to the public Geoportal.

Work and Jobs are hidden in the default staff UI. Set `VITE_SHOW_WORK_MANAGEMENT=true` when starting Vite or building the frontend to preview them locally. The GEOMG v2 release flag still controls access to the deployed staff app.

The sibling app supports a mounted UI at `/admin/` and API at `/admin/api/v1/`. The public API keeps its operational endpoints at `/api/v1/admin`. Administrators create an alpha tester by email. Every tester has the catalog staff role across all Sets and standalone Resources. They can create and edit records, edit published records, change publication, run bulk edits and CSV imports, reassign Resources between Sets, delete Resources, and create, update, retire or restore Sources and Sets. Existing testers receive role changes at their next request. Only administrators can provision accounts and issue password reset codes. Testers use a staff-provided single-use setup code and a local password. Institutional authentication remains the production requirement.

See the [public documentation policy](../docs/security_docs_policy.md) for the boundary around operational runbooks.

The [asset management guide](../docs/backend/geomg_assets.md) covers inventory adoption, the persistent inbox, Resource attachments and CSV manifest jobs.

## Set Activity Log

Open a Set and choose **Add Activity** to record a curation event. The date
defaults to today and accepts historical dates. A blank count means the count
was unrecorded or inapplicable. Enter zero to record that no records were added
or retired. Each entry can be edited or deleted on its Set. The **Activities**
page lists entries across the Sets you can access and supports filtering by Set,
activity type, and inclusive date range.

The staff API provides `GET /api/v1/admin/activities`,
`GET /api/v1/admin/activities/{activity_id}`, and
`GET /api/v1/admin/sets/{set_id}/activities`. Use `set_id`, `activity_type`,
`date_from`, `date_to`, `order` (`asc` or `desc`), `offset`, and `limit` on the
cross-Set list. Reads require the human staff grants for reading Sets, Sources,
and Set activities. Writes also require `sets:update`. Retired Sets require
`sets:retired-read`. The existing Set history records system events separately.

From this directory, import a prepared UTF-8 CSV against the local GEOMG API:

```sh
python3 scripts/import_set_activities.py historical-activities.csv
```

Use these headers and existing Set IDs:

```csv
set_id,date,activity_type,notes,new_records,retired_records
county-maps,2020-04-17,review,Checked the county portal,0,
```

Valid activity types are `harvest`, `acquisition`, `ingest`, `review`, `enrich`,
`update`, `retire`, and `other`. The script reports CSV line numbers for invalid
records and saves eligible rows. Only `set_id`, `date` and `activity_type` are
required. Submit only corrected rows in a new file. Running the identical
file again under the same staff identity replays the original result.
Use `--api` for a different loopback origin and `--cookie-file` when the local
API requires a signed-in staff session.
