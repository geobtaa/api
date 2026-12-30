# OGM Viewer integration

The application consumes a source-built prerelease of
[geobtaa/ogm-viewer](https://github.com/geobtaa/ogm-viewer/tree/feature/viewer-integration),
based on upstream v1.8.0. The dependency key remains `ogm-viewer`; the tarball
contains `@geobtaa/ogm-viewer` version `1.8.0-btaa.2`. `package.json` names an
exact release asset URL and `package-lock.json` pins its integrity.
`fork-build.json` inside the installed package identifies its source commit,
upstream baseline, build Node version, and lockfile hash. No upstream PRs have
been opened for this work.

Feature popups suppress the scroll shadows when the attribute table fits within
one CSS pixel. This keeps the last row readable at fractional Safari page zoom
while preserving scroll cues for longer tables. See [viewer PR #8](https://github.com/geobtaa/ogm-viewer/pull/8)
and [Web Awesome #3158](https://github.com/shoelace-style/webawesome/issues/3158).

The fork retains support for comma-separated resource bounding boxes, fixing the
initial map extent for records such as `cugir-007910`. The fork includes a WMS
browser regression covering delayed capabilities loading.

UW–Madison Image API records use an encoded slash (`%2F`) in the identifier.
When the publisher's `info.json` expands that slash, the viewer keeps the
requested encoding for image tiles and Downloads links. See
[viewer issue #3](https://github.com/geobtaa/ogm-viewer/issues/3) for a live example.

The public Resource page and standalone viewer use the same preview references.
They accept a URL, a labeled link, or a list of links. The viewer receives
the first usable URL for each single-link protocol. WMS and WMTS also need
a layer identifier. Downloads retain their labels and order. The adapter
leaves the stored record unchanged.

Records with multiple PMTiles archives show one preview tab per archive, in metadata order. See [viewer issue #7](https://github.com/geobtaa/ogm-viewer/issues/7).

Upstream v1.8.0 adds explicit view bounds, keeps map popups in view, and resolves
IIIF canvas annotation targets to their images. The fork follows [upstream main through 21cb530](https://github.com/OpenGeoMetadata/ogm-viewer/commit/21cb53080e59bf554726512603e2f3a61d6eb05c). Its Development Seed 0.10.0 renderer supports band-separate Cloud Optimized GeoTIFFs, including the [1893 Purdue campus map](https://geo.btaa.org/resources/b1g_09d_gNo2SklDD7hP).
A manifest with linked georeference annotations can display multiple maps in
the **Georeferenced content** tab.

## Ownership and contracts

The fork contains separate changes for selection/navigation events, optional
embedding controls, optional manifest presentation, and browser regression tests.
The [fork maintenance guide](https://github.com/geobtaa/ogm-viewer/blob/feature/viewer-integration/FORK.md)
describes their packaging and upgrade process. These changes live in TypeScript
source; there are no application postinstall edits to compiled viewer bundles.

`ResourceViewer.tsx` is the React adapter. It listens for public `previewChange`
and `imageChange` events, caches each preview's image, rejects old-record events,
and publishes only the active image preview. The event types are imported from
`ogm-viewer/lib`, rather than copied into the application.

`imageChange` identifies the preview and record and supplies `sequence`,
`pageIndex`, and the opened `image`. Sequence indices are viewer image indices,
not IIIF canvas indices; `occurrence` distinguishes repeated image URLs.
`image: null` clears downloads during loading, page transitions, or failure.
Optional `image.service` contains already-loaded Image API capabilities.
`viewerImageDownloads.ts` derives links from those capabilities without a
second manifest request. Publisher-provided downloads remain application-owned.

The Downloads picker dispatches `imageNavigationRequest` with the selected
record/preview identity, URL, and index. Both the adapter and viewer validate
the request; the viewer's resulting events remain authoritative. Application
code does not inspect private OpenSeadragon objects or viewer shadow DOM.

The resource page opts into `external-preview-tabs` and renders the viewer's
`previewTabsChange` choices beside Fullscreen and Open in new tab. A single
preview keeps its selected tab. Map Overlay joins the same list when available.
Selecting a preview calls `selectPreviewTab`. As previews load or recover, OGM
Viewer updates the list of visible tabs and their active and disabled states.
[Viewer issue #6](https://github.com/geobtaa/ogm-viewer/issues/6) documents the
Ann Arbor example. Standalone mode uses its built-in
navigation. Both modes use `omit-location`, `prefer-manifest` and
`hide-single-tab`. The resource page also sets `hide-menubar`. The fork's defaults preserve
upstream behavior. Location-only records do not mount a viewer. Presentation
uses Stencil state and initial-render attributes rather than DOM patching.

The application fullscreen toolbar shares its expanded state with `ResourceViewer`
through React context. The viewer fills the frame below the toolbar while expanded,
and returns to its embedded height on exit. Browser tests cover map and image
canvases, native fullscreen, and the viewport fallback.

## Opening map extent

On resource pages and in the standalone Geoportal viewer, regional records open
at the zoom fitted to their catalog extent. For a single regional PMTiles vector
source with a polygon-only zoom-0 sample, the viewer can pan once toward the
area-weighted latitude after fitting. It keeps the fitted zoom and longitude,
reduces the pan if visible extent edges would leave the viewport, and yields
to user navigation. Missing or slow samples keep the original view.

When the catalog extent is missing or spans at least 350° of
longitude, the Geoportal checks the map source. If the only map source is a
PMTiles archive and its footprint also spans at least 350°, the preview opens
around the archive's suggested center. It fits a 120°-wide continental window
to the viewport. For example, Stanford's U.S. airports open over North America
even though the archive includes Pacific territories and suggests zoom 5.

For nearly global MVT archives, the viewer checks the zoom-0 world tile when
available. A compact frame requires at least three sampled features, a longitude
span up to 40°, an archive latitude span up to 40°, and a suggested center
inside the sample. The viewer fits the wrapped longitude span and the full
archive latitude span with padding.
This brings both main islands into view for New Zealand records spanning the
date line.

For a broader sample around the suggested center, the viewer fits the sampled
longitude span and full archive latitude span when connected lines or polygons
cover at least 120° of longitude without a gap and the sample fits within 180°.
The initial margins are 3° east and west and 2° north and south. For polygons,
the latitude of the opening view gives 75% weight to the area-weighted footprint
and 25% to the bounds midpoint in map coordinates. Tiny polar islands have
little influence. The viewer also estimates the effective number of polygons
by dividing the squared total area by the sum of the squared feature areas.
At 100 or more, it uses 75% of the original frame width and height so densely
subdivided regions open closer. Scattered airport
points, worldwide layers, and missing or slow tiles retain the continental view.

Regional archives use their source extent. An unusable center or the default
zero longitude, latitude, and zoom falls back to the archive extent. Records
with several map sources retain their combined coverage. Search and the
Location panel use the record's original geometry.

## Basemap controls

The top-right controls start with zoom and compass, then fullscreen, then the
basemap picker. View-specific tools follow. In resource previews these are
layer opacity and globe projection. Keyboard focus follows the same order.

API and MCP embeds load the browser modules at `/api/v1/viewer-assets/`.
Docker images include these modules. A local API can use the frontend’s
`npm ci --legacy-peer-deps` installation or install just the viewer from the
repository root.

```sh
python backend/scripts/install_viewer_assets.py frontend/package-lock.json frontend/node_modules/ogm-viewer/dist/components
```

OpenFreeMap Positron is the default for interactive maps and for newly rendered
location and bounding-box thumbnails. On resource map previews, the droplet
opens layer controls, including opacity. The stacked-layers button opens the
same basemap picker as the sidebar map. A selected style is remembered on this
site. Static thumbnails use the configured renderer style regardless of that
browser preference. The externally hosted Allmaps iframe controls its own basemap.

## Verification and upgrades

1. Review the fork's focused source commits against the candidate upstream release.
2. Build and run its source/component tests and local-fixture browser suite.
3. Package a new prerelease from committed source; never replace an existing asset.
4. Update the application's exact asset URL and lockfile together. Run clean `npm ci`,
   focused component tests, `npm run test:viewer:browser`, and `npm run build`.
5. Use `make frontend-reset` after dependency/config changes and hard-refresh.
   Check representative live IIIF, ArcGIS, COG, and Allmaps records before deployment.

The browser suite runs actual components in development and production builds.
It is separate from Vitest's mocked component tests; both are useful. Fixtures
are local and network-independent. Ports 4180 and 4181 must be free.

The viewer source build bundles its decoder and MapLibre workers and WASM assets.
The application no longer substitutes worker paths, WASM paths, or basemap URLs
in compiled JavaScript; it supplies basemap URLs through public component props.

When an upstream release supplies equivalent contracts, replace the dependency,
adjust the thin adapter if necessary, and retain the browser tests. Review
`hasOgmContentPreview` at each upgrade because its supported-reference list
currently mirrors the pinned viewer's capabilities.
