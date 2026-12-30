# Testing daily GEOMG catalog work

The [December regression checklist](catalog_regression_checklist.md) maps
each original catalog report to tests or acceptance steps.

Start with a task a curator needs to finish. For example, find 198 maps,
change publication across pages, review a spreadsheet update,
move a map and verify the next export. A passing test means the curator can
finish the task and the saved data agrees with what they saw.

## Run 100 simulated staff sessions

Use Python 3.14, uv and Docker with the admin development dependencies
installed. Run from the repository root.

```sh
make -C admin staff-sessions
make -C admin staff-sessions GEOMG_SEEDS=17,20
```

The first command runs seeds 1 through 100. The second replays two sessions.
The suite runs on demand, independently of the browser build and CI. Each
seed uses a fresh disposable PostgreSQL schema. The tests call the admin API
in process with injected staff identities. They exercise authorization and
persistence but skip login, browser controls, the public index and network
latency. Sessions simulate workflows without measuring simultaneous-user load.

One action is one task from the staff member's point of view, such as a
previewed CSV update or a bulk edit followed by undo. Each session shuffles
19 tasks and finishes with a checked export. Setup, verification requests,
the second actor's edit and retries do not count as separate tasks.

| Case | Coverage |
| --- | --- |
| Every session | Search across pages and for zero matches, export a saved selection, edit a title, change publication and recover from a conflicting edit |
| Every fifth seed | Use the standard catalog editor grants. Recover by reloading before changing publication. |
| Other seeds | Add identity management for a manager. Exercise group publication, Set assignment and removal, bulk subject append and reversal, unchanged CSV preview and spreadsheet updates. |
| Size | Cycle through 1, 24, 25, 26, 198 and 301 matches plus a control outside the search. The largest case crosses the bulk editor's 250-row chunk boundary. |
| Conflict | A second identity saves after the first read or preview. Expect a 409 with no extra write. For CSV, inspect the affected row, export fresh data, preserve the colleague's title and reapply the Set change. |

The test checks seeded Resource columns, expected update and association
event counts and the exact set of queued Resource versions after each save.
It repeats each Resource write with the original request key and checks the
receipt and database again. Session output records the seed, role, size,
ordered tasks and totals. If an assertion fails, replay that seed on the same
revision and Python version. The last printed task is the one in progress.
The run stops that session and pytest continues with the next seed.

## Run and replay browser cases

Use Node 24, npm, Python 3.14, uv and Docker. From the repository root, run
`make -C admin install` for initial setup. Then choose a run.

| Purpose | Command |
| --- | --- |
| Fixed regression suite, including the 198 matches from issue #614 | `make -C admin e2e` |
| Exercise 26, 49, 50, 51 and 198 matches in one build | `make -C admin e2e GEOMG_SEEDS=616,615,621,617,614` |
| Replay a failure from seed 621 | `make -C admin e2e GEOMG_SEEDS=621` |

The seed list replaces the default seed. Fixed browser cases still run.
The GEOMG Admin CI job runs seed 614 and a second seed from the pull request
number or workflow run number. A rerun of the same job keeps its seeds.
Failures include the seed in the pytest case name and the actions in captured
output. Replay at the same revision with the same Python version.

Playwright signs in to the built app mounted at `/admin/`. Each case uses
a temporary account and an isolated schema in local `geomg_test`. The browser
blocks requests outside the mounted test app. Use synthetic data only.
`make -C admin test-db-down` stops the disposable database.

### Browser coverage

- Open **Import ID** and **Code**, sort and page through suggestions, and
  check that picking exact values excludes similarly named batches and codes.
  Combine **Date Range** and **Publication Status** and check the CSV for
  published Resources accessioned at the end of the selected day.
- Combine a keyword, Resource ID and excluded publication state. From page two,
  select all matches, export, then return to page one and export again.
  Both CSVs must contain the same IDs. Confirm a bulk Code edit and verify
  the matching and excluded rows in PostgreSQL.
- In `admin/backend/tests/staff_browser.py`, every seed exercises one checked
  record, the first page and all search matches. The order, publication targets,
  starting versions, Set membership, publication mix and individual record
  vary. Every browser catalog includes two Sets, standalone and suppressed Resources,
  all four publication states and a record outside the search.
- Each selection must export exactly the intended IDs, including those
  ineligible for publication. The menu must explain exclusions. For a page
  or all matches, confirm the action with the expected changed count.
  Escape must preserve the all-matches selection and return focus to Actions. After each
  save the visible badge must agree before and after reload. An independent
  expected catalog checks every ID, assignment, state, version, deletion flag,
  suppression flag, Code and seeded descriptive fields in PostgreSQL.
  Retired records and records already in the target state keep their versions.
- An editor cancels and then confirms an individual restoration. Another
  restore across all 51 matches changes only the remaining retired Resources.
  Check the stored states and versions after each step.

- A manager uploads only ID, title and Set ID to move a Resource and edit
  its title. The test compares every exported cell by ID afterward.
- Two tabs edit a draft. The second title wins and the first tab’s description
  survives. Neither ordinary save sends a version number.
- A second tab removes a Resource from its Set after the first tab saves a
  selection. The bulk move must identify and skip that Resource, preserve the
  new assignment and update only eligible rows. Both tabs share one login.
- A local catalog editor publishes one Resource and then all eligible
  matches. A partial CSV upload changes a Set, a Code with leading zeros and
  a title starting with an apostrophe. The test checks that other values
  survive. The two-tab conflict test also uses the standard editor grants.
- [Fixed CSV journeys](geomg_publication.md#run-the-csv-and-staff-browser-tests-locally)
  exercise creation, Distribution links, duplicate IDs, unchanged reimports,
  deletion and recovery from a deleted Set.

This suite checks the admin app, API and database. The local schema has no
Geoportal worker. A successful save does not prove that public search or
detail has caught up.

### Test recovery from an interruption

Each browser seed also runs seven cases in `admin/backend/tests/staff_recovery.py`.
The seed varies the records, Set membership and publication mix. Every seed
exercises every fault so a rare interruption stays covered.

| Interruption | Expected recovery |
| --- | --- |
| Temporary failure fetching Sets or Resource detail | Retry on the same screen. Preserve pasted CSV and Set scope or return to the filtered search. |
| Temporary failure previewing or applying CSV | Keep the spreadsheet. Retry and verify exactly one update. |
| Temporary failure fetching group publication counts | Reopen Actions and publish the original selection. |
| Lost response after a CSV import or group publication committed | Repeat the action. Compare the saved catalog after the first commit and after retry, including versions and untouched records. |

The browser intercepts one request on the local test server. For temporary
failures it returns HTTP 503 before the handler runs. For lost responses it
waits for the real save to succeed, then drops the response. Each test
checks that the interruption actually occurred. Use the browser replay
command above with the failing seed to reproduce it.

## Extend coverage in order of risk

Use the following as a proposed backlog. Validate priorities with a short
walkthrough of each curator's last ordinary batch and last blocked batch.
Record the steps, permissions, approximate sizes and expected outcome without
copying staff files. Keep different roles separate even when the steps match.

| Next journey | Conditions to vary | What must hold |
| --- | --- | --- |
| Edit a Resource and return to the search | Unsaved fields, Set change, back navigation, two staff sessions | Keep the draft and filters. Save changed fields on the current draft. The last save wins for the same field. |
| Bulk edit, preview, apply and revert | Append or remove subjects, mixed eligibility, later edit by another user | Preserve list order and unrelated values. Preview counts match the save. Revert leaves newer edits intact. |
| Import a mixed spreadsheet | Blank versus omitted fields, duplicate IDs, changes after preview, retry after lost response | Report the affected IDs and recovery step. Apply each ready row once. Verify the next export and Activity. |
| Organize a collection | Create a Source and Sets, reassign records, add or correct review and harvest entries | Preserve IDs, derive the correct Source, update counts and dates, and keep history accessible. |
| Confirm public visibility in a separate local integration test | Published, unlisted, suppressed, deleted, slow indexing | Check ordinary search, exact import ID, direct detail and sitemap against the [publication rules](geomg_publication.md). |

## Turn a failure into a regression

When a blocker appears, preserve the seed, role and action sequence. Reduce
it to the smallest failing example, confirm it fails before the fix, and
add it as a permanent named regression. Track which workflows, roles,
selection sizes and recovery paths ran. A high pass count can hide a missing
workflow.

## Resource profile v2

The 63 rows in `admin/backend/contracts/resource_profile.json` follow the
GeoBTAA Resource Metadata Profile v2 in field order. The editor, validation,
bulk operations and CSV exchange use this registry. When changing it, run
`make -C admin backend-test`, `make -C admin frontend-test` and the browser
journeys above. The focused checks are in `tests/test_resource_profile.py`,
`tests/test_sets.py`, `ResourceEditor.test.tsx` and `Sets.test.tsx`.

Open **Schema** in the admin header to browse all 12 Resource sections.
The field guide link in each editor section opens a separate tab so an
unsaved draft stays in place. Search by label, technical name or CSV heading.
For example, search for `Provider` to find Institutional Holdings. Expand a
field for examples, entry rules and CSV mappings. The **CSV field guide**
link on Resource CSV import opens the standard columns with example cells
for repeatable fields. Filter by **Required to publish** to see the
publication checks separately from OGM export warnings.

The read-only endpoint `GET /api/v1/admin/contracts/resources/schema` requires
`resources:read`. Keep descriptions and examples with the profile rows.
The endpoint uses the current CSV mappings and controlled vocabularies and
does not query catalog records. Run `tests/test_api_contracts.py` and the
schema journey in `tests/staff_browser.py` when the reference changes.

- When GEOMG generates a Source, Set or Resource ID, expect a 12-character
  NanoID using letters and digits except `1lI0Oouv5Ss`. GEOMG retries collisions
  for generated IDs. Existing IDs and IDs supplied for CSV matching stay unchanged.
  A blank title stays empty. Check [Title and Resource Class](geomg_publication.md#required-metadata)
  before publishing.
  Missing OGM fields appear as export warnings. A legacy published record
  may keep existing gaps when unrelated metadata changes.
- A Set editor needs Set update and Source use permissions to change the
  parent. Resources in that Set immediately use the new parent. Removing a
  Set preserves the current Source. For standalone Resources, use the
  Source picker or a CSV with `ID,Source ID`. Use `(none)` to remove the
  Source. An explicit Source must match a supplied Set.
- Check the template and selected export for field labels
  such as **Title** and **Resource Class**. Verify that `Maps|Datasets` and
  `1898|1899` each import as two values. Check that empty lists export as
  blank cells and that negative Bounding Box and Centroid coordinates have
  no leading apostrophe. Keep **CSV Encoding** and reimport
  an unchanged export. The preview should show no changes.
  Omitted columns preserve fields. Blank
  editable metadata cells clear existing values. A blank association cell
  keeps the current assignment. Select the destination Set when creating
  new managed records. Older technical exports still import.
- Verify that the Resources toolbar has no export links. Select rows and choose
  **Actions → Export selected Distributions CSV**. Verify one row per saved link
  on the selected Resources. Import the links through the Distribution workflow.
- In the Distributions group, Access Links CSV uses `institution_code,access_url`
  for one Resource at a time. Review replacement rows and save the edit.
  Neither related table is included in standard Resource export.
- The ISO 639-2 lookup in `contracts/iso639-2.json` uses the bibliographic
  code, alternative code and English names from the
  [Library of Congress table](https://www.loc.gov/standards/iso639-2/php/code_list.php).
  Resource Class and Theme use the [Aardvark vocabularies](https://opengeometadata.org/ogm-aardvark/).

### Compatibility and review items

The editor opens on Description. Use the tabs on the left or the Section
menu on narrow screens to change groups. With a tab focused, use the up and
down arrow keys to move between sections. Set and publication controls
remain available across groups. System dates and language labels are
read-only. Creation defaults do not repair older records.

- Search for a managing Set by title or ID on the new Resource form. Check
  that the selected Set stays selected while you filter the list.
- Use letters, digits, hyphens and underscores for new IDs in the form and
  CSV. Keep historical IDs verbatim on update.
- Try Draft, Published and Unpublished in [Resource CSV](geomg_publication.md#update-metadata-by-csv).
  A new transition to retired must fail. An existing retired row can retain
  its state or return to Draft.
- Change Date Range and Bounding Box twice, then clear them. Confirm that
  calculated Index Year and Centroid follow both edits and clear with the
  source. Repeat with manual values and check they survive. Values saved
  before GEOMG tracked their origin are treated as manual. Bulk undo
  restores both the old values and whether GEOMG calculated them.
- OGM preview converts a single `1900-1910` range to `[1900 TO 1910]`.
  Multiple ranges keep their stored strings pending the
  [mapping decision in #651](https://github.com/geobtaa/api/issues/651).
- Edit a field, switch metadata tabs and open **OGM Viewer** in the Resource
  header. The dialog shows the last saved version. Press **Escape** or choose
  **Close** and check that the selected tab and unsaved edits are intact.
  Save the change and reopen the viewer to check the updated record.
- Attach a labeled PMTiles file to a public, published Resource without a
  bounding box. Open **OGM Viewer** and check that the map draws the archive's
  features and shows the layer after zooming. With two files of the same
  preview type, switch files using the labeled selector above the viewer.
  Check that download links keep their labels. The viewer uses one URL per
  protocol without changing saved Distributions or exported metadata.
- Check the OGM preview separately from the editing controls. Distributions
  become a JSON-encoded string in `dct_references_s`. Access Links appear
  as an object mapping institution codes to URLs in `b1g_access_s`.
- Verify that a wrong FAST or GeoNames hostname, an HTTPS image URL without
  a host or a week date in Date Issued produces a warning and preserves the
  original text. Enter either Luiseño or Luiseno and check that the saved
  code is `lui` and Language String shows Luiseño.
- Compare the digits and coordinate order in a high-precision Bounding Box
  and the exported OGM envelope.

Suggestions use a bounded sample of visible catalog values.
Mediators use the participating libraries from the
shared Source vocabulary. Review that list against the
[BTAA-GIN institutions](https://gin.btaa.org/team/institutions/) when membership changes.
Self-references and unresolved IDs produce warnings. Resolution checks only
records visible to the current editor. Do not treat a successful
save as certification of a complete OGM export.
