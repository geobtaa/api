# GEOMG Resource publication

On the Resources page, each result has a badge showing its saved state.
Draft is gray, Published is green and Unpublished is red. Check a result,
open **Actions** and choose **Publish**, **Unpublish** or **Set as Draft**
under **Publication State**. With one row checked, the action saves immediately
and uses individual Resource permissions. For multiple rows or **Select all …
matches**, review the affected count and confirm the change. Results and facet
counts refresh after saving. A Resource that no longer matches the filters
disappears from the list.

The **Publication state** dropdown above the metadata tabs shows the saved
state. Save metadata edits before choosing **Draft**, **Published** or
**Unpublished**. Each choice applies immediately to the version on screen.
Staff without permission see the saved state and the reason it cannot change.
If another editor saved a newer version, load it and review
the Resource before trying again.

| State | Action | Public effect |
| --- | --- | --- |
| Draft | Set as Draft | Keep work in progress available by direct link and import ID only. |
| Published | Publish | Make metadata available in Geoportal search and on the Resource page. |
| Unpublished | Unpublish | Remove from ordinary search and keep access by direct link and import ID. |

Suppression is independent of publication. A suppressed Resource can be
published and viewed by direct link. It stays out of Geoportal search,
including import ID searches, and the sitemap. Changing publication preserves
the suppression flag.

For Resources without suppression, Draft and Unpublished are unlisted.
Anyone with the URL or import ID can view them.
Use `/resources/{id}` or `/search?import_id={id}` on the Geoportal.
The latter uses the exact `include_filters[import_id][]` filter in the search API.
Unlisted pages and import searches send
`X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`. This asks compliant
crawlers to keep them out of search results. Deleted records remain unavailable.

Staff can move between any two of these states. Metadata and Distributions
are preserved when changing state.
Publishing metadata does not change access rights to the underlying data.
A Resource can stand alone without a Source or Set. Changing publication
requires `resources:read`, `resources:update` and `resources:edit-published`.
Staff can access standalone Resources they created or use
`resources:intake-manage` to work with other staff’s standalone Resources.
For assigned Resources, staff still need access to the managing Set.

### Restore retired Resources to Draft

On a retired Resource, choose **Restore to Draft** beside its state. In
Resources, check rows or select all matches across pages and choose **Actions → Restore to Draft**. You can also choose **Restore to Draft** in
the publication controls on a Set or Source. Review the scope and count.
Cancel or press Escape to leave everything unchanged.

Only retired Resources return to Draft. Ordinary publication commands skip
them. Restoring preserves metadata (including Date Retired), links, suppression
and assignments. Anyone with a direct link can view a restored draft again.
It stays out of ordinary search. Publish it separately when ready.

The staff API returns `can_restore` for individual Resources and
`restorable` in group publication summaries. Send `"restore_retired": true`
with `"target": "draft"` on the publication PUT, using the current
`lock_version` for a Resource or the reviewed `revision` for a group.
The usual publication permissions, request headers and bulk access checks
apply. Each restored Resource gets an Activity entry and a Geoportal refresh
request. Refresh stale records or selections before reviewing again.

Retiring or deleting a Set leaves publication controls available for its
retained Resources. A retired Resource has no publication dropdown.

## Save draft and unpublished Resources

For a single text or date field, erase the value in its input or choose
**Clear**. Both remove the value on save, including a draft Title. Erasing
a Bounding Box also removes its calculated Centroid and preserves a manual
Centroid. In an editor API request, an empty string in `values` for these
fields has the same effect as including the field in `clear_fields`.

The editor saves only fields you change or clear. If another editor has saved
the same field in the meantime, the last save wins. A repeatable field counts
as one field, including its full list of values. Other fields keep the latest
saved values. Changes to published metadata still require a reviewed preview.

## Update metadata by CSV

Select Resources and choose **Actions → Export selected CSV**. Edit the
spreadsheet and keep each ID.
On **Resources CSV import**, choose **All accessible Resources** for a file
that spans Sets or includes unassigned Resources. Selecting a Set limits
updates to that Set, including moves into it, and assigns new Resources to it.

The standard template and exports use the field labels shown in the editor.
Enter a single value as plain text. Separate multiple values with a pipe.
For example, a spreadsheet can contain these rows.

```csv
ID,Title,Resource Class,Index Year
map-1,City atlas,Maps,1898
map-2,County survey,Maps|Datasets,1898|1899
```

Keep **CSV Encoding** when editing an export. For unusual values like a
description containing a literal pipe, the exporter quotes each value inside
the cell. In a `geomg-v2` row, `"A|B"|"C"` represents two values.

Both standard and technical exports leave empty lists blank. Reimporting
an unchanged blank cell preserves an already empty list. GEOMG still reads
the `\0` marker in older `geomg-v2` files.

Resource template and export requests default to `format=labels`. Older
files with technical field names and JSON arrays still import. API clients
that need those files can request `format=technical`. Existing GEOMG v1 files
still import. Templates and exports return 422 for the retired `format=geomg`.

For a targeted update, include **ID** and just the columns you want to edit.
Omitted columns keep existing values. A blank editable
metadata cell clears its value, and a blank **Distributions** cell removes
all links. New IDs must use letters, digits, hyphens and underscores.
Keep historical IDs exactly as exported, including spaces or slashes.

When you edit Date Range or Bounding Box, GEOMG refreshes the Index Year
or Centroid it calculated. This also works when a full export includes
the previous calculated values. Change those cells to supply your own
values instead. Clearing a source field removes its calculated value.
Manual overrides and older values of unknown origin stay in place.

The importer accepts the `TRUE` and `FALSE` cells that Excel and Google Sheets
save. It reads slash dates in **Date Accessioned**, **Date Retired** and
**Date Issued** as month/day/year, so check the preview if your spreadsheet
uses day/month order. A two-digit year means 20xx for the accession and retired
dates. For **Date Issued** it is kept as typed with a warning, unless it matches
the saved date.

Review the proposed changes before applying them. An older spreadsheet can
overwrite edits made since export, even if a cell still contains its original
value. The importer ignores legacy `lock_version` and **Lock Version** columns.
If a Resource changes between preview and confirmation, preview the file
again to review the new values.

A title like `'90s street map`
keeps its apostrophe. The exporter adds a protective apostrophe before
`=`, `+`, `-`, `@`, tab, carriage return, newline or another apostrophe.
Numeric Bounding Box and Centroid coordinates keep their signs without
an apostrophe. Import removes protective apostrophes from marked rows,
including older exports. To enter a literal apostrophe before one of those
characters, double the apostrophe.

Local catalog editors can import spreadsheets, change Set assignments, make
bulk edits and delete Resources within their existing access scope. Deletion
always asks for confirmation. Deleting Sources or Sets and managing staff
accounts remain limited to administrators.

Matching IDs update existing Resources in place. Set **Publication State**
(`publication_state` or `b1g_publication_state_s`) to `draft`, `published`,
or `unpublished`. A blank or omitted state keeps the current state
for existing IDs and creates drafts for new IDs.

State changes require `resources:edit-published`. New Resources can start
in any of the three states with or without a Set.
Publishing checks the metadata after applying the row's edits. Keep required
fields populated when editing a published Resource. You can unpublish and
remove a required value in the same row. CSV cannot retire a Resource.
For an existing retired record, keep the exported state or set it to
`draft` to restore it. Publish separately. Staff can create and update Resources in a retired Set. With **All accessible
Resources** selected, the default import accepts a different Set ID on each
new row. Leave it blank to create a standalone Resource.
To update Resources retained after Set deletion, choose **All accessible Resources**.

Only ready rows are applied. Check the row report for blocked IDs before
retrying.
Keep the original IDs when correcting rows to avoid creating new Resources.

## Assign, change or clear a Resource's Set

Set assignment is optional. A Resource without a Set is a standalone
Resource. Changing the Set never changes the Resource ID, metadata or
publication state, and needs no confirmation or written reason.

- **One Resource:** the **Set** field at the top of the Resource editor shows
  the current Set and its Source. Choose **Change Set** (or **Assign Set**)
  and pick a Set, or choose **Remove from Set** to make the Resource
  standalone. Editing pauses while the Set saves and the Resource reloads.
  Unsaved metadata edits stay in the form and save onto the new version.
  If someone else saved the Resource in the meantime, the editor
  shows its usual comparison first. The Set pickers include retired Sets for
  staff with `sets:retired-read`.
- **Many Resources:** on the Resources page, check rows or use
  **Select all … matches**, then choose **Actions → Change Set**. The
  dialog saves the selection when it opens. If that fails, choose
  **Retry selection** before picking a destination Set or **Remove from Sets**.
  The system skips Resources awaiting an attachment or changed since the
  selection was saved. Download the CSV report for all skipped IDs and next steps.
  The rest move in one save. Resources already in the destination keep
  their versions.
- **CSV:** see the next section.

Any publication state can move, including into or out of a retired Set.
Resources in a retired or deleted Set stay editable, individually, in bulk
and through CSV. A deleted Set cannot receive Resources, but its
retained Resources can leave it. Staff need `resources:associate` and access
to the current and destination Sets. Standalone Resources are visible only to
their creator and to staff with `resources:intake-manage`, so removing a Set
is refused when it would hide the Resource from you: the editor shows the
reason, Actions lists the row as excluded and CSV marks the row blocked.
Ask the creator or an intake manager, or move it to another Set instead. Each Set involved records a
`resource.associated` Activity entry naming the Resource.

API: `PUT /resources/{id}/set` takes `source_set_id` (current Set or null),
`target_set_id` (destination or null to clear) and `resource_version`.
`PUT /resources/selections/{selection_id}/set` takes `target_set_id` and
returns `changed`, `unchanged`, `excluded`, `exclusion_reasons` and up to 200
`exclusions` rows. Older clients may still send `reason` and `confirmed`;
`confirmed` is ignored and a nonblank `reason` is kept in Activity.

### Move existing Resources between Sets with CSV

1. In the exported CSV, put the destination **Set ID** on each row to move,
   or `(none)` to make the Resource standalone. A blank Set ID keeps the
   current assignment, even if you select a different Set in the dropdown.
   Leave **Source ID** blank or enter the destination Set's Source ID. When
   clearing, the exported Source ID may stay as it was. The Resource inherits
   its Source from the Set.
2. Choose **All accessible Resources** (required for `(none)` and for moves
   out of the selected Set) or select the destination Set. Preview the file
   and check the old and new Sets, Source changes and move count.
3. Apply the ready rows. Export again to verify the new assignments.

The usual Resource import and editing permissions also apply. For pending attachments,
wait for the upload to finish and preview again. Validation jobs can continue. Metadata, publication and
Set changes on one row save together in a single revision.

### Reviewed local Set mappings

`admin/scripts/link_resource_sets.py` previews explicit assignments by default.
Use a null origin or destination Set ID for standalone Resources. Supply
the reviewed Resource version, current Source and code, and versions of
the named Sets. Notes are optional. Use `--apply` to submit eligible moves.
The preflight and outcome reports identify conflicts for individual review.
Replaying a completed move leaves it unchanged.

### Export and import Distribution links

On **Resources**, check rows or select all matches and choose
**Actions → Export selected Distributions CSV**.
For one Resource, open its **Distributions**
tab and choose **Export saved Distributions CSV**. Unsaved edits stay in the form.

The file contains one row per saved link in Resource ID and link order.
Resources without links contribute no rows. Keep the `_csv_encoding` column
when editing an export so spreadsheet escapes are reversed on import.
The CSV import pages also offer **Export Distributions CSV** for the selected
Set or all accessible Resources.

On **Resources CSV import**, choose **Import Distribution links**. Use one row
per link with the columns `friendlier_id`, `reference_type`, `distribution_url`
and an optional `label`. An invalid link excludes that Resource's group so a
replacement cannot silently remove existing links. Other valid groups can proceed.
Enter the Resource ID in `friendlier_id`. **Add links** keeps
existing links and appends new ones. **Replace links** uses the complete list
in file order for each included Resource.

Both modes support draft, unpublished and published Resources. Published edits require
`resources:edit-published` and access to the Resource.
Review the public changes in the preview. Applying the file preserves the
publication state and queues a Geoportal refresh.

### Validate a Resource CSV export

The GEOMG [Resource CSV schema](../../admin/backend/contracts/resource_csv.json)
defines the standard headings in order, repeatable fields, required cells and
value types. To check a downloaded standard export or header-only template
from the repository root, run this command with Python 3.

```sh
python3 admin/backend/app/resources/csv_schema.py resources.csv
```

The validator reads one record at a time. It reports the number of data rows
on success and exits with status 1 on the first error. Row 1 is the first
data row after the header. An error such as `Row 2, Index Year: expected a
whole number` identifies the cell to inspect.

The automated tests check files generated by the API and downloaded in
Chromium, including filtered and selected exports. Update the schema and
tests together when the standard export format changes. This check applies
only to generated standard files. Staff can still import partial files,
legacy GEOMG files and technical exports through the usual preview.

### Run the CSV and staff browser tests locally

With Node 24, npm, Python 3.14, uv and Docker available, run these commands
from the repository root.

```sh
make -C admin install
make -C admin e2e
```

The GEOMG Admin **Resource CSV end-to-end** CI job runs these tests.
Playwright opens the built admin in Chromium, signs in with a temporary
account, downloads the template and uploads four Resources. It checks
metadata updates with blank states, transitions among the three publication states,
unchanged reimports and duplicate IDs. It imports a Distribution for a published
Resource with blank optional fields and verifies the catalog and database
before deleting the test records through Actions. A second case exports
seven published Resources from a deleted Set, changes just the Set and Source
IDs, then checks the entire CSV after reassignment.

The [staff workflow tests](geomg_staff_testing.md) also combine publication,
selection, export, targeted CSV updates and Set changes across tabs.
Each test uses a fresh schema in the disposable local `geomg_test` database.
The schema is dropped even when assertions fail. Run `make -C admin test-db-down`
to stop the disposable database after testing.

## Publish groups of Resources

Source and Set detail pages show state counts for eligible Resources. Choose
a target state and select the action beside it to review the change. A Set
covers its current Resources. A Source covers its accessible standalone
Resources and accessible Resources in its Sets, including retired and
deleted Sets. The preview and change use the same account scope. The action leaves Source and Set status
unchanged and has no effect on future additions.

On the Resources page, search or filter by **Publication state**. Check
multiple rows or use the checkbox above the results to select the page.
For a search with more than one page, **Select all … matches** saves the
matching IDs and versions across every page. Use **Clear** to start a new selection.

Before a group change, the confirmation dialog identifies the scope, counts
Resources that will change, those already in the target state and those
excluded, and explains the effect on Geoportal search. Check the count on
the confirmation button. **Cancel** or Escape keeps the selection without
saving. If the group changed, refresh counts for a Source or Set, or refresh
the search results and select the Resources again.

The **Actions** menu groups commands under **Publication State**, **Resource
Updates**, **CSV Exports** and **Selection**. Empty groups stay
hidden. Under **Resource Updates**, choose **Change Set** or **Edit metadata**.
Under **Selection**, review the saved IDs and versions to see which Resources
have changed, or choose **Delete selected** to open the deletion review.
The deletion count covers the entire selection, including Resources excluded
from publication changes. Check the count before confirming.
**Bulk edit history** in the page header lists metadata edit previews,
confirmed edits and reversals. Publication changes appear in Activity.

Group changes require the Resource permissions above plus
`resources:bulk-update`, `sets:read` and `sources:read`. Source actions require
access to every current Set in that Source. A search selection can include
multiple Sets and standalone Resources. The menu groups exclusions by reason.
Choose **Review affected Resources** to see each selected ID, its version and
any publication restriction. Eligible Resources can change even when other
rows are excluded. Resources already in the target state keep their versions.

If a selected version or assignment changes, select the results again.
Publishing checks required metadata on every selected Resource. Complete
Resources are published. Incomplete ones stay unchanged, and the result lists
their IDs and missing fields so you can correct them and publish again.

## Required metadata

**Save a draft.** Every saved Resource has an ID and a publication state.
Leave the ID blank on the new Resource form to generate one. For CSV
creation, supply a unique ID. New Resources default to Draft, Resource
Class `Other` and Access Rights `Public`. A draft can have a blank Title.
These defaults do not fill gaps on existing records.

**Publish or republish.** Check these two fields before choosing Published.
The same checks apply to individual and bulk publication. CSV import checks
the values after applying the row's edits.

| Editor section | Required metadata |
| --- | --- |
| Description | **Title** (`dct_title_s`) must contain text beyond whitespace. |
| Categories | **Resource Class** (`gbl_resourceClass_sm`) must contain at least one value. Remove any blank entries. |

An older published Resource can still receive unrelated edits if a required
field is missing. To clear an existing Title or Resource Class, unpublish
first or unpublish in the same CSV row. Supply both fields before republishing.

**Review OGM export warnings.** Description, Institutional Holdings, Language,
License, Access Rights and Distributions are optional for publication. The
editor separately flags missing Description, Institutional Holdings, Bounding
Box, Geometry, Access Rights or Distributions for OGM export. It also flags
nonstandard Access Rights and a missing Format for a single download.
These warnings do not block publication. GEOMG supplies Metadata Version
(`Aardvark`) in the OGM preview.

### Resource Code

**Code** (`b1g_code_s`) is optional text. Edit it under **Collection Management**
or in CSV. Use the **Code** filter to find exact matches, including leading
zeros. Clearing the field preserves the original upload history.

The `resource_code_01` migration recovers nonblank text codes from earlier
imports for undeleted Resources with a missing Code and no recorded edit to
that field. It queues affected Resources for indexing.

## Staff API

Ordinary `PATCH /api/v1/admin/resources/{resource_id}` requests omit
`lock_version`. API clients that explicitly send a revision still request
a conditional write. Publication changes and published edit previews require
the reviewed revision. The app also uses revisions for bulk undo and refreshes.

Both the search results from `GET /api/v1/admin/resources` and the detail
response from `GET /api/v1/admin/resources/{resource_id}` include each
Resource's `publication_targets` and `publication_blocker`. These reflect
individual editing permissions independently of bulk access.
When a transition is available, send the target and
reviewed version to `PUT /api/v1/admin/resources/{resource_id}/publication`.
Include `X-GEOMG-Request: 1` and a UUID in `Idempotency-Key`. Reuse that UUID
only when retrying the same request.

```json
{
  "lock_version": 3,
  "target": "unpublished"
}
```

A successful request updates both publication state fields, increments the
version, records the previous and new states in Activity and queues a public
refresh in one transaction. The response contains the updated Resource.
`projection_status` changes from `pending` to `live` or `unlisted` after the
public search and detail checks succeed. A stale version returns HTTP 409.
Missing required metadata returns HTTP 422 with field labels.

### Group endpoints

Use `GET` on one of the following paths to read eligible state counts,
the excluded count, counts by reason (`exclusion_reasons`) and a revision.
Send `PUT` to the same path with `target`, `revision` and the mutation
headers above. The result includes
the target state and the count changed. When publishing, `incomplete` counts
the Resources left unchanged for missing metadata and `incomplete_resources`
lists the first ten with their `missing` field labels. For publication and
reassignment, `report_url` links to the complete CSV of exclusions when
present. Only the submitter can download it while the records remain accessible. Each changed Resource receives
an Activity entry and a Geoportal refresh request in the same transaction.

- `/api/v1/admin/sources/{source_id}/publication`
- `/api/v1/admin/sets/{set_id}/publication`
- `/api/v1/admin/resources/selections/{selection_id}/publication`

Create a search selection with `POST /api/v1/admin/resources/selections`
using the current query, Set and filters. Include `ids` for selected rows.
`GET /api/v1/admin/resources/selections/{selection_id}` returns the paginated
membership with a `publication_blocker` message or null for each Resource.

### Delete selected Resources

Send `POST /api/v1/admin/catalog-deletions/preview` with `kind` set to
`resources`, `cascade` set to false and either `ids` (up to 100 explicit IDs)
or `selection_id` (the saved selection UUID). After reviewing the count,
send the same body with `preview_hash` and the mutation headers to
`POST /api/v1/admin/catalog-deletions`. The server checks deletion permission,
selection ownership, access, Set assignments and versions before soft deletion.
New search matches are never included. A stale selection requires reselection.

## Find Resources for a bulk action

The Resources page has four quick filters. Choose **Date Range** for
Date Accessioned, Date Created or Date Retired. Choose **Publication Status**
for draft, published, unpublished or retired records. You can use both
together, such as finding published Resources accessioned last month.

Choose **Import ID** or **Code** to browse the available values.
Type part of a value to narrow the list. Select a
suggestion for an exact match, then choose **Apply**. For example, selecting
`MN-1` leaves out `MN-10`. Applying typed text without selecting a suggestion
matches partial values. Batches start with the newest dated imports. Both
lists show counts and support sorting and paging.

The main search accepts keywords, a Resource ID, a full Import ID or a Code.
Use double quotes to keep a phrase together. Open **Advanced Search** and
choose **Add Condition** to combine fields with the keyword search.

- **AND** starts a required group. **OR** adds an alternative to the
  previous group. For example, `Title: rivers AND Place: Iowa OR Place: Ohio`
  requires rivers in the title and either Iowa or Ohio in Place.
- **NOT** excludes a match anywhere in the results. A Resource with no
  value in that field stays in the results.
- **Date Accessioned** includes both endpoint days in UTC. Leave either
  end blank for an open range. **Year Range** matches an index year or an
  overlapping coverage interval. **Map Overlay** appears when the catalog
  has readable Allmaps annotations.

Choose an active condition to edit it or × to remove it. **Reset** removes
advanced conditions. **Clear all** also clears the keyword search. A Set
opened from its own page stays in scope until you choose **Clear Set filter**.
**Select all … matches** stays active as you page through the same search.
Changing the applied criteria clears that selection. Individual checkboxes
apply to the current page.

### Resource search API

GEOMG searches stored metadata in PostgreSQL. Keyword matching uses
case-insensitive substrings across the Resource's text and list fields.
It does not use Geoportal relevance scores, generated summaries, derived
license names or related collection titles.

Pass `q`, optional `set_id` and the same `filters` object to browse, selection
creation and filtered CSV export. Encode `filters` as JSON for GET requests.
For example, the following filter selects a batch and excludes a Code.

```json
{
  "adv_q": [
    {"op": "AND", "f": "imports", "q": "batch-1", "exact": true},
    {"op": "NOT", "f": "code", "q": "MN-1", "exact": true}
  ]
}
```

`GET /api/v1/admin/resources/facets` lists the available facet keys.
The builder also accepts `all_fields`, `id`, `title`, `description` and
`year_range`. Range rows use `from` and/or `to` strings in place of `q`.
For suggestions, send the other required groups and exclusions to
`GET /api/v1/admin/resources/facets/{field}`. Omit the row being edited
and its OR alternatives. Existing facet maps in saved links still work.

## Export selected Resources

Check individual rows, select a page or use **Select all … matches** to include
every page. Open **Actions** and choose **Export selected CSV** for metadata
or **Export selected Distributions CSV** for links. Both downloads use the
selected IDs and the current saved values for those Resources.

For a saved selection, use
`GET /api/v1/admin/resources/csv/export?selection_id={selection_id}&format=labels`.
For Distribution links, use `GET /api/v1/admin/resources/csv/distributions/export`
with the same scope parameters (`q`, `set_id`, `filters`, repeated `ids`, or a
`selection_id` alone).
Only the staff member who created the selection can export it. If any member
is no longer accessible, the download returns 404. Combining a selection ID
with search criteria or explicit IDs returns 422.

## Bulk metadata edits

In **Resources**, check rows or choose **Select all … matches**, then choose
**Actions → Edit metadata**. Add one or more fields and choose one
operation per field. Each Resource starts with its own saved values.

| List operation | Result |
| --- | --- |
| Replace all values | Use the supplied list in place of the existing list. |
| Append values | Keep existing values in order and add each missing value once, in input order. |
| Remove matching values | Remove every exact match. Text comparisons include case and whitespace. Missing values have no effect. |
| Clear all values | Set the field to null. Removing the last matching item instead leaves an empty list. |

For example, appending `Lakes` to Subjects leaves `["Water", "Lakes"]`
unchanged and turns `["Fishing"]` into `["Fishing", "Lakes"]`.
To leave the field untouched, choose **Remove … from edit**.

Staff need Resource read, update and bulk-update permissions. Editing published
Resources also requires `resources:edit-published` and access to the Resource.
Bulk metadata edits preserve the publication state.
Draft, unpublished and published Resources can change, including those in
retired or deleted Sets. Retired Resources and Resources awaiting an attachment are skipped.
A change or revert that would empty a populated required field on a published
Resource marks the entire row read-only. Other eligible rows can still change.
The preview and results show why each row is skipped and how to fix it, with
counts by reason across every page. The staff API returns these as `reason` on
each item and `skip_reasons` on the action.

Use **Preview changes** to check the old and proposed values. Confirmation
rechecks access and versions, records Activity, and queues a Geoportal refresh
for each changed Resource. **Bulk edit history → Preview revert** prepares a
new preview of the saved original values. Later edits appear as conflicts.

The staff API accepts a saved selection ID at
`POST /api/v1/admin/resource-bulk-actions`. For example, this preview adds
a subject, removes an index year, replaces the format and clears a note.

```json
{
  "selection_id": "6568ed3f-ae20-4109-b04e-35b232f558de",
  "append_values": {"dct_subject_sm": ["Lakes"]},
  "remove_values": {"gbl_indexYear_im": [1999]},
  "values": {"dct_format_s": "GeoJSON"},
  "clear_fields": ["gbl_displayNote_sm"]
}
```

Use `GET /api/v1/admin/resource-bulk-actions/{action_id}` to inspect the
preview. Send `{"confirmed": true}` to `PUT` on its `/confirmation` endpoint
to apply it. Send a `POST` to its `/reversions` endpoint to preview a revert.
