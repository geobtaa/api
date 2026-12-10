# Dependency security maintenance

Install committed npm lockfiles with `npm ci` and Python lockfiles with
`uv sync --frozen`. Run audits separately in `frontend/`, `admin/frontend/`,
and `backend/tools/maplibre-static-prototype/`; they have independent dependency
trees. GitHub alerts reflect its scanned branch, so a local lockfile fix does
not immediately close an alert.

## December 2026 updates

The frontend overrides retain patched transitive dependencies while their
parents still request vulnerable versions:

- `node-gyp` 13 supports `tar` 8's Web Streams API. Overriding `tar` alone under
  an older node-gyp is incompatible. The main frontend requires Node 22.22.2,
  24.15.0, or a supported newer release, as specified in `package.json`.
- OpenTelemetry HTTP instrumentation is updated to 0.222 while AppSignal's
  upstream dependency range still stops below that release.
- Loaders.gl textures and its version-4 core use 4.5.5. Texture compression is
  an optional peer in this version, removing the unused `texture-compressor`
  and vulnerable `image-size` dependency without forcing image-size's changed
  API into the old compressor.
- Pa11y CI uses globby 11's CommonJS API to avoid its old glob 7 dependency.
  Patched glob, minimatch, cross-spawn, fflate, css-what, and ws versions are
  retained through overrides where necessary.

The admin frontend updates React Router, Vite, Vitest, Happy DOM, and affected
transitive dependencies. The admin backend locks Mako 1.4.3.

## Native renderer follow-up

The standalone MapLibre static-rendering prototype still requires tar 7 through
`@maplibre/maplibre-gl-native` → `@acalcutt/node-pre-gyp`. Its lockfile uses
tar 7.5.24, which fixes one advisory but does **not** fix the advisories requiring
tar 8. These alerts must remain open.

Forcing tar 8.0.2 into that installer fails `npm ci` with
`TypeError: dest.on is not a function`: the installer pipes a Node readable
stream into the Web writable stream returned by tar 8. Wait for or contribute
an upstream installer migration, then update the parent and verify a clean
native-module install and render. Do not use a tar-only major override or
dismiss the remaining alerts as fixed.

After dependency changes, run the relevant tests and builds, audit the resolved
trees, and run `make frontend-reset` for a running local Compose frontend.
