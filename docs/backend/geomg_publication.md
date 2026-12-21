# GEOMG Resource publication

On the Resources page, each result has a badge showing its saved state.
Draft is gray, Published is green and Unpublished is red. Check a result,
open **Bulk Actions** and choose **Publish**, **Unpublish** or **Set as Draft**
under **Publication State**. The action saves immediately and uses the
individual Resource permissions when one row is checked. Results and facet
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

Only Published Resources are eligible for the sitemap and ordinary search.
Draft and Unpublished are unlisted. Anyone with the URL or import ID can
view them. Use `/resources/{id}` or `/search?import_id={id}` on the Geoportal.
The latter uses the exact `include_filters[import_id][]` filter in the search API.
Unlisted pages and import searches send
`X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`. This asks compliant
crawlers to keep them out of search results. Deleted records remain unavailable.

Staff can move between any two of these states. Metadata and Distributions
are preserved when changing state.
Publishing metadata does not change access rights to the underlying data.
Staff need `resources:read`, `resources:update` and `resources:edit-published`
within the managing Set's scope. The Set must exist and cannot be retired or
deleted. Suppressed and retired Resources have no publication action.

## Publish groups of Resources

Source and Set detail pages show state counts for eligible Resources. A Set
covers its current Resources. A Source covers the Resources managed by its
current Sets. The action leaves Source and Set status unchanged and has no
effect on future additions.

On the Resources page, search or filter by **Publication state**. Check
multiple rows or use the checkbox above the results to select the page.
For a search with more than one page, **Select all … matches** saves the
matching IDs and versions across every page. Check the selected count beside
**Bulk Actions** before choosing a publication action. There is no confirmation
dialog. Use **Clear** to start a new selection.

**Bulk Actions** also includes metadata editing and selection review. Checked
rows can be exported as CSV or deleted after a separate deletion review.
**Bulk edit history** in the page header lists metadata edit previews,
confirmed edits and reversals. Publication changes appear in Activity.

Group changes require the Resource permissions above plus
`resources:bulk-update`, `sets:read` and `sources:read`. Source actions require
access to every current Set in that Source. The counts exclude ineligible
Resources, including those without a current managing Set. Resources already
in the target state keep their versions. If a version changes or a record
fails the publication checks, nothing changes. Refresh the counts or select
the search results again after resolving the problem.

## Required metadata

Publishing and republishing check the saved ID and the following fields.

| Editor tab | Required fields |
| --- | --- |
| Description | Title, Descriptions, Languages, Metadata version (`Aardvark`) |
| People & subjects | Provider |
| Rights | Access rights (`Public` or `Restricted`), Licenses |
| Additional metadata | Language labels |

These checks use the same required descriptive fields as Resource CSV import.
Legacy administrative columns such as Code, Date Accessioned and Accrual Method
are import evidence. Staff can unpublish an incomplete record and fill in the
missing metadata before republishing.

## Staff API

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
the excluded count and a revision. Send `PUT` to the same path with
`target` and `revision` and the mutation headers above. The result includes
the target state and the count changed. Each changed Resource receives
an Activity entry and a Geoportal refresh request in the same transaction.

- `/api/v1/admin/sources/{source_id}/publication`
- `/api/v1/admin/sets/{set_id}/publication`
- `/api/v1/admin/resources/selections/{selection_id}/publication`

Create a search selection with `POST /api/v1/admin/resources/selections`
using the current query, Set and filters. Include `ids` for selected rows.
