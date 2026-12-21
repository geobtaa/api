# GEOMG Resource publication

The Resource editor shows the saved publication state above the metadata tabs.
Save any changes before choosing **Publish** or **Unpublish**. The confirmation
applies only to the version on screen. If another editor saved a newer version,
load it and review the Resource before confirming again.

| Saved state | Action | Public effect |
| --- | --- | --- |
| Draft or unpublished | Publish | Make metadata available in Geoportal search and on the Resource page. |
| Published | Unpublish | Remove the search result and public page. Keep the Resource in GEOMG. |

Publishing metadata does not change access rights to the underlying data.
Staff need `resources:read`, `resources:update` and `resources:edit-published`
within the managing Set's scope. The Set must exist and cannot be retired or
deleted. Suppressed and retired Resources have no publication action.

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

`GET /api/v1/admin/resources/{resource_id}` returns `publication_target` and
`publication_blocker`. When a transition is available, send the target and
reviewed version to `PUT /api/v1/admin/resources/{resource_id}/publication`.
Include `X-GEOMG-Request: 1` and a UUID in `Idempotency-Key`. Reuse that UUID
only when retrying the same request.

```json
{
  "lock_version": 3,
  "target": "unpublished",
  "confirmed": true
}
```

A successful request updates both publication state fields, increments the
version, records the previous and new states in Activity and queues a public
refresh in one transaction. The response contains the updated Resource.
`projection_status` changes from `pending` to `live` or `removed` after the
public search and detail checks succeed. A stale version returns HTTP 409.
Missing required metadata returns HTTP 422 with field labels.
