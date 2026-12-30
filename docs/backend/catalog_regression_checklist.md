# December 2026 catalog regression checklist

This checklist covers the 23 original GEOMG issues and 10 Geoportal issues
reported through December 29. A closed GEOMG issue can mean that tracking
moved to the API repository. Use the original reproduction and the current
acceptance criteria together.

**Covered** means there is an automated check for the reported behavior.
**Partial** identifies the part still to exercise. **Pending** describes
what a future change must demonstrate. **Review** needs a human decision
or comparison. These are local checks with synthetic records.

## Replay GEOMG checks

Run the following from the project root after [local test setup](geomg_staff_testing.md).
The first command checks API behavior against disposable PostgreSQL schemas.
The next two run the editor components and the signed-in browser journeys.

```sh
make -C admin backend-test
make -C admin frontend-test
make -C admin e2e GEOMG_SEEDS=614,639
```

Use `make -C admin staff-sessions` for randomized sequences and retries.
Run the fixed cases too. A random sample may miss a particular file shape,
selection sequence or role. See [staff workflow tests](geomg_staff_testing.md)
for the fault scenarios, data checks and replay instructions.

The files below are in `admin/backend/tests` unless otherwise noted.
Use an editor for everyday catalog operations and an explicitly authorized
manager for deletion and catalog administration. Exercise denied actions
with a restricted account.

| Original / current | Coverage | How to verify |
| --- | --- | --- |
| [GEOMG #92](https://github.com/geobtaa/geomg-v2/issues/92) | Covered | `test_sources.py` and `test_sources_api.py` create a standalone Source with a generated ID and default active status. Round-trip multiple content types, places, contributor, URL and notes. Check edit versions, invalid input and staff-only access. |
| [GEOMG #93](https://github.com/geobtaa/geomg-v2/issues/93) | Covered | `test_workflow_catalog.py` and the workflow UI tests create a workflow and attach it to two Sets. Edit its label and description, check both Sets, block deletion until detached and confirm the selector reflects the catalog. |
| [GEOMG #94](https://github.com/geobtaa/geomg-v2/issues/94) / [API #620](https://github.com/geobtaa/api/issues/620) | Partial | `test_set_metadata.py` checks migration, discrete tags, dates and browse filters. Compare every requested field and browse column with the saved Set. Include the notes rename and Markdown below. |
| [GEOMG #95](https://github.com/geobtaa/geomg-v2/issues/95) | Covered | `test_catalog_deletions.py` covers individual, batch and cascade operations. Check parent-only retention, stale versions, denied scope, and exactly 198 selected Resources with a later addition left untouched. |
| [GEOMG #96](https://github.com/geobtaa/geomg-v2/issues/96) / [API #630](https://github.com/geobtaa/api/issues/630) | Pending | At desktop width, edit a title and open then close the viewer. The editor should use the available width and preserve the unsaved title. The current layout reserves a preview column. |
| [GEOMG #100](https://github.com/geobtaa/geomg-v2/issues/100) / [API #616](https://github.com/geobtaa/api/issues/616) | Covered | `test_change_source_keeps_identity_and_requires_source_use` checks authorization, stale versions, retries, both Source listings and the existing Resource. `Sets.test.tsx` reopens the editor and detail page after moving the Set. |
| [GEOMG #101](https://github.com/geobtaa/geomg-v2/issues/101) / [API #631](https://github.com/geobtaa/api/issues/631) | Covered | `test_resource_csv_geomg.py` previews and applies short technical, friendly and legacy headers. Omitted fields survive, blank editable cells clear and a missing ID or missing new title is rejected. |
| [GEOMG #102](https://github.com/geobtaa/geomg-v2/issues/102) / [API #619](https://github.com/geobtaa/api/issues/619) | Covered | `staff_browser.py`, `test_resource_editor.py` and `test_group_publication.py` change publication individually and across pages. Check badges on reload, exclusions, standalone Resources, required metadata and queued changes. Public index propagation requires a separate integration check. |
| [GEOMG #103](https://github.com/geobtaa/geomg-v2/issues/103) | Covered | `test_source_filtered_export_and_published_updates` starts with a Source filter and 112 matches. Try Select all directly, then select the first page before Select all. Each file must have the same 112 IDs and metadata, with no revision column. Exclude the unrelated record. |
| [GEOMG #104](https://github.com/geobtaa/geomg-v2/issues/104) / [API #632](https://github.com/geobtaa/api/issues/632) | Partial | Selection and CSV controls work in `staff_browser.py`. Check Create Resource and Import beneath the heading, separate all-match actions from selection actions, and compare counts and pagination on a narrow screen. |
| [GEOMG #105](https://github.com/geobtaa/geomg-v2/issues/105) / [API #623](https://github.com/geobtaa/api/issues/623) | Pending | Combine an ID or metadata keyword with a date range and an exclusion in Advanced Search. Edit and clear criteria, go back from a record, then check the same IDs in the export and bulk selection. The sidebar is still present. |
| [GEOMG #106](https://github.com/geobtaa/geomg-v2/issues/106) / [API #633](https://github.com/geobtaa/api/issues/633) | Pending | Verify a compact table with linked title, copyable ID, class, publication and accession date. Toggle optional columns, reload, paginate and verify the same selection and export. The current browse view is a list. |
| [GEOMG #107](https://github.com/geobtaa/geomg-v2/issues/107) | Covered | `test_staff_csv.py` exercises default and scoped updates, mixed outcomes, restriction messages and replay. The 112-match case updates existing published IDs in place. Check total count and unchanged rows. |
| [GEOMG #108](https://github.com/geobtaa/geomg-v2/issues/108) / [API #617](https://github.com/geobtaa/api/issues/617) | Covered | `test_resource_csv_geomg.py` and `test_source_linking.py` preserve Code, migrate upload evidence, filter exact values including leading zeros and keep an explicit clear empty after migration. |
| [GEOMG #109](https://github.com/geobtaa/geomg-v2/issues/109) / [API #618](https://github.com/geobtaa/api/issues/618) | Covered | `staff_browser.py`, `resource_csv_browser.py` and `test_staff_csv.py` assign, move and clear Sets through the UI and spreadsheets. Include deleted origins, a stale second tab, inaccessible destinations and no written justification. |
| [GEOMG #110](https://github.com/geobtaa/geomg-v2/issues/110) / [API #614](https://github.com/geobtaa/api/issues/614) | Covered | Browser seed 614 exercises individual, page and all-match actions across Sets with 198 matches. Explain retired exclusions and save eligible rows. `test_catalog_deletions.py` verifies deletion separately with the required grant. |
| [GEOMG #111](https://github.com/geobtaa/geomg-v2/issues/111) / [API #615](https://github.com/geobtaa/api/issues/615) | Review | Compare current contributor instructions and product guidance with the linked principles. Check that repetitive catalog tasks can be completed without redundant confirmation or justification. Review superseded requirements explicitly. |
| [GEOMG #112](https://github.com/geobtaa/geomg-v2/issues/112) / [API #624](https://github.com/geobtaa/api/issues/624) | Partial | In an isolated catalog, create real-shaped synthetic Sources and Sets, import existing IDs and move batches through the UI and CSV. Check Code, versions and metadata. The full rehearsal depends on changing a Set’s Source. No live data cleanup is part of this test. |
| [GEOMG #113](https://github.com/geobtaa/geomg-v2/issues/113) | Covered | `test_distribution_import_rechecks_published_edit_access` checks Add links and Replace links, access revoked after preview, saved links, suppression and publication state. `resource_csv_browser.py` imports a link while published. |
| [GEOMG #114](https://github.com/geobtaa/geomg-v2/issues/114) | Covered | The 112-match browser case updates published rows with blank Provider, License and B1G Language. `test_staff_csv.py` checks publication on final values. The separate Language field remains required. |
| [GEOMG #115](https://github.com/geobtaa/geomg-v2/issues/115) / [API #625](https://github.com/geobtaa/api/issues/625) | Covered | [Resource profile checks](#resource-profile-checks) exercise draft creation, validation, Source changes, editor recovery and CSV round trips. See [profile compatibility notes](geomg_staff_testing.md#resource-profile-v2) for legacy values and OGM mapping decisions. |
| [GEOMG #116](https://github.com/geobtaa/geomg-v2/issues/116) / [API #621](https://github.com/geobtaa/api/issues/621) | Pending | Save headings, lists, links, emphasis, tables and code in Set scope and notes. Check formatted detail, unchanged Markdown on edit and inert unsupported HTML. |
| [GEOMG #117](https://github.com/geobtaa/geomg-v2/issues/117) / [API #622](https://github.com/geobtaa/api/issues/622) | Covered | `test_set_metadata.py` checks saved notes across upgrades, downgrades and retries. `test_sets_api.py` and `Sets.test.tsx` check `set_notes` and the Set notes label in the editor and detail view. `test_staff_csv.py` round-trips multiline notes and clears them while preserving Source `admin_notes`. |

### Resource profile checks

Use the working profile linked from [GEOMG #115](https://github.com/geobtaa/geomg-v2/issues/115)
and the current [API #625](https://github.com/geobtaa/api/issues/625) criteria.
Compare the field names with `admin/frontend/src/resources/editor.contract.fixture.json`.
Check ID, publication, associations, system fields and nested tables in their
own controls before treating a missing editor entry as an unsupported field.

1. `test_resource_profile.py` checks untitled manual and ID-only CSV drafts,
   creation defaults and publication requirements. A missing Distribution
   triggers an OGM warning while publication and metadata preview still work.
2. The batch Source test moves two drafts from a standalone Source into a
   Set with a different parent. Clearing the Set retains the new Source in
   facets and exports. The IDs and explicitly chosen Resource Class survive.
3. The CSV example test imports all standard profile columns, checks their
   exported values and previews an unchanged reimport. A second import edits
   only the title and verifies every other exported cell.
4. `staff_browser.py` creates a blank draft, checks the Untitled placeholder
   and fills the editable fields across all sections. Saving from Distributions
   focuses an invalid bounding box in Spatial. After correction and reload,
   every value must match its example.
5. The link tests in `staff_browser.py` verify that a save from another
   section focuses the invalid Distribution or Access Link row and keeps
   unsaved edits. Exporting and reimporting Access Links must preserve the
   separate Distribution, even when the access URL contains a comma.
6. `test_resource_bulk.py` checks that three identical Date Issued warnings
   appear as one warning with a count of three and that all edits persist.

## Geoportal checks

Use the public application test dependencies for this section. In
`frontend/`, install the locked dependencies and run the popup test with
Playwright WebKit and Chromium. The test serves the bundled viewer locally
and does not request external map data.

```sh
npx playwright install webkit chromium
npx playwright test browser-tests/attributes.spec.ts --browser=webkit
npx playwright test browser-tests/attributes.spec.ts --browser=chromium
```

| Issue | Coverage | How to verify |
| --- | --- | --- |
| [API #538](https://github.com/geobtaa/api/issues/538) | Covered | Run `backend/tests/services/test_licensed_access_repository.py`. Codes 16, 17 and 18 must resolve to Washington, Oregon and Southern California respectively. Keep the legacy codes working. |
| [API #563](https://github.com/geobtaa/api/issues/563) | Covered | Run [local relevance tests](search.md#local-relevance-validation) with an isolated Elasticsearch service. Use metadata-only matches for dates, language, format, scale, reference system and provenance. Check quoted and advanced queries, ranges, filters, facets and maps. |
| [API #581](https://github.com/geobtaa/api/issues/581) | Pending | On a layer with opacity controls, check the droplet tooltip and accessible name by mouse and keyboard. Expect “Map opacity” and a separate layer toggle. |
| [API #597](https://github.com/geobtaa/api/issues/597) | Pending | Compare a BTAA-GIN provider, another provider and a missing provider in results and detail. Only the first should show an accessible Archived badge. |
| [API #598](https://github.com/geobtaa/api/issues/598) | Pending | Index records with a named provider, missing provider, null and empty string. Verify Institutional Holdings, no blank options or counts, and exact drill-down IDs. |
| [API #599](https://github.com/geobtaa/api/issues/599) | Pending | Serve equivalent OpenIndexMaps features with `thumbnailUrl` / `downloadUrl`, legacy uppercase URL suffixes, and `thumbUrl` / `download`. Check the thumbnail, destination, filename and missing-link fallback. |
| [API #600](https://github.com/geobtaa/api/issues/600) | Covered | `attributes.spec.ts` checks the last row of a three-field popup at 75% and 100% CSS zoom and confirms scroll cues on a 22-row table. A manual Safari page-zoom check covers device-specific rendering. |
| [API #601](https://github.com/geobtaa/api/issues/601) | Pending | Open List with enough results and facets to overflow. Wheel over the facets before scrolling results. Check immediate facet movement and header clearance, then compare Gallery and Map. |
| [API #612](https://github.com/geobtaa/api/issues/612) | Review | Agree on DOI eligibility and versioning. With a stub registrar check metadata, repeated submissions, identifier persistence and failures without registering live identifiers. |
| [API #613](https://github.com/geobtaa/api/issues/613) | Pending | Select an imagery basemap, inspect a known feature, switch back and reload. Preserve extent, overlay, opacity and the saved preference. Use local tile fixtures. |

An older request, [API #276](https://github.com/geobtaa/api/issues/276),
was raised again in December. Test a stable asset link with a synthetic
file. Change the backing storage location and confirm the same public link
returns the same bytes while retaining access restrictions.
