# Geographic extent

The Geographic extent facet estimates a resource's administrative coverage from
its cataloged `dcat_bbox`. It does not describe printed map scale or guarantee
that features fill the box. The reference source is Overture Divisions; existing
WOF place facets and location autocomplete retain their existing behavior.

## Classification

The classifier uses land-clipped `division_area` polygons joined to `division`
identities. Country boundaries are worldwide; detailed state/county categories
cover the 50 U.S. states and D.C. U.S. dependencies and territories are deferred.
The default Overture hierarchy supplies county-to-state associations.

Coverage is the fraction of administrative land inside the resource box. Extent
fit is the fraction of the resource box inside the administrative envelope.
Whole-area matches require coverage of at least 90% and extent fit of at least
80%. Areas are ellipsoidal square meters; wrapped longitude bounds are split at
the dateline. The original footprint is not buffered or silently expanded.

Classification order:

1. Missing, invalid, or zero-area bounds: **Unknown**.
2. At least 350 degrees longitude and 160 degrees latitude: **Global**.
3. Whole country (including a separate contiguous-U.S. reference): **National**.
4. Whole U.S. state: **Statewide**.
5. Whole U.S. county: **County-wide**.
6. Two countries each contributing at least 20% of intersected land: **International**.
7. At least 20% coverage of each of two U.S. states: **Multi-state**.
8. At least 80% county-envelope fit and less than 90% of its area: **Local**.
9. Remaining supported U.S. extents: **Regional**, assigned to the dominant state.
10. Unsupported detail or offshore extents: **Unknown**.

Competing whole-area matches sort by coverage, fit, and division ID. Ambiguous
reference variants are reported separately. Iceland-wide maps are National;
Reykjavik detail and open-Pacific surveys are Unknown in this version.

## API

Use `include_filters[geo_extent][]=statewide` and
`include_filters[geo_extent_state][]=<Overture division ID>` to select a state's
statewide resources. Category identifiers are `local`, `county_wide`, `regional`,
`statewide`, `multi_state`, `national`, `international`, `global`, and `unknown`.

Both fields always combine repeated includes with OR, even when
`include_filter_operator=and`. Different fields combine with AND. Existing
`exclude_filters` and `fq` syntax work. Their facet counts omit their own include
selection, retain exclusions, and respect all other search filters and visibility.
The same eligibility applies to map aggregations. Default spatial ranking does
not change.

State IDs identify the **matched extent**, not incidental state intersections.
Statewide records contain only their matched state. Local and County-wide inherit
the county's state, Regional uses its dominant state, and Multi-state contains
qualifying states. Broader and Unknown records have no extent state.

`/api/v1/search/facets/geo_extent_state` returns separate values and labels;
search by state name with `q_facet`. Search facet attributes include `valueLabels`
for active-filter display, including selections whose current count is zero.
`/api/v1/resources/{id}/spatial-facets` adds an `extent` object when ready, including
category, matched divisions/states, measurements, reason, source, release, and
classifier version. Existing spatial facet fields remain compatible.

## Local development

Use the project's backend Python environment and configured local Docker services.
Run the normal migrations first; `install_overture_extent` creates the additive
PostGIS tables. The importer downloads filtered GeoParquet into `/tmp/btaa-overture`
and stages database writes transactionally. A ready release is immutable.
Release records retain the observed schema, attribution, and ODbL license;
division and area records retain the original source metadata and feature versions.

```bash
make overture-import OVERTURE_RELEASE=2026-10-21.0
make extent-audit EXTENT_ARGS='--report /tmp/extent-audit.jsonl'
make extent-backfill
make extent-reindex
```

`EXTENT_ARGS='--after RESOURCE_ID --batch-size 500'` resumes an audit/backfill.
Backfills reuse current fingerprints, so restarting without `--after` is safe.
Audit performs no database writes. The JSONL report includes classifications,
Unknown reasons, near-threshold matches, and Pennsylvania metadata review cues.
Titles influence audit cues only, never the classifier. Suspect source boxes
must be corrected through catalog curation.

`--source /path/to/theme=divisions` supports local GeoParquet input. Cached
extractions are release-specific; use a separate `--cache-dir` for alternative
fixture sources. Interrupted extraction leaves an uncommitted partial file.

Only a complete fresh index may adopt a new Overture release/classifier version.
Incremental writers use the target index's pinned release. Index validation checks
all documents before setting `extent_ready`; the UI receives no extent facets
before readiness, and explicit extent filters return HTTP 503. Release imports
alone do not activate a facet or change existing search results. Detailed deployed
rollout procedures belong in restricted operations documentation.

## Tests and provenance

Unit tests use synthetic boundaries, including Pennsylvania, dateline, and ocean
cases. Set `BTAA_SKIP_TEST_DB=1 EXTENT_INTEGRATION=1` to run
`tests/elasticsearch/test_extent_integration.py` against local services; it creates
and removes its own schema/index. Ordinary classifier/facet unit tests need no
services when `BTAA_SKIP_TEST_DB=1`.

Reference data: [Overture Divisions](https://docs.overturemaps.org/guides/divisions/).
Attribution: © OpenStreetMap contributors, Overture Maps Foundation.
The divisions data is licensed under ODbL; retain source attribution and license
metadata when redistributing reference data. See
[Overture attribution and licensing](https://docs.overturemaps.org/attribution/).
