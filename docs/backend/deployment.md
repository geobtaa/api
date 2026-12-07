# Deployment

Detailed deployment and release operations are restricted to the private
operations documentation maintained by University of Minnesota Web Development.

This public page intentionally does not include deploy commands, host inventory,
SSH setup, secret-file names, bootstrap steps, rollback procedures, or
production troubleshooting commands.

Public contributors should use the local development, testing, architecture,
and API documentation in this repository. UMN Web Development deployers should
use the restricted operations runbook for release and production procedures.

Production smoke checks are tied to completed deployments rather than pushes
to the integration branch. Dispatch setup, access requirements, and recovery
when checks cannot be queued belong in the restricted operations runbook.

## GEOMG v2 release flag

`GEOMG_V2_ENABLED` controls the staff UI and API, public catalog reads, and the
GEOMG Bridge and projector. The shared Geoportal configuration defaults to
`false`. The dev2 profiles explicitly opt in. The alpha accepts only the literal
`true` on dev2. Production keeps the legacy catalog and Bridge even if a stale
alpha setting is present. Requests to `/admin` and its subpaths return 404
while the flag is off. Production retains its existing `/api/v1/admin` routes
and authentication.

The flag is read at process startup. Keep the public API, staff service and
projector on the same release setting. The flag selects application behavior.
The dev2 API refuses to serve legacy reads against an adopted catalog, where
staff drafts may be present. Pair each mode with its matching database and index.
Standalone development and test instances of the staff app run locally.
