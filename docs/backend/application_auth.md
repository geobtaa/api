# Application authentication

CILogon authenticates campus identities; the application authorizes individual
BTAA GIN members. Analytics requires `analytics:view`. Existing machine API keys
and administrative API credentials remain separate. Future resource editing can
use the same identity/session service with its own explicit permissions.

## Identity and enrollment

Use the [BTAA GIN people roster](https://gin.btaa.org/team/people/) as a membership
reference. Review current team members and operations staff; alumni are not
implicitly eligible. Confirm each recipient address and exact campus entity ID
from [CILogon's provider list](https://cilogon.org/idplist/) before inviting them.
Do not commit a membership list, invitations, or real recipient addresses.

A seven-day invitation proves possession of the emailed link. Enrollment also
requires the specified campus's `idp` claim. Email claims may be missing or differ
from the invitation address; they do not identify or merge users. The permanent
identity is `(issuer, subject)` within an environment. Missing campus claims,
wrong campuses, revoked/expired invitations, and disabled users fail closed.
Invitations must not be forwarded.

Opening a link creates ten-minute browser enrollment context and removes the
link token from the rendered URL. It does not redeem the invitation. A same-origin
POST begins OIDC Authorization Code authentication with S256 PKCE, state, and
nonce. Authlib validates the signed ID token; UserInfo must have the same subject.
The callback atomically consumes the invitation and grants access. Subsequent
logins need no invitation. There is no shared-password fallback or public signup.

Postgres contains `app_auth_users`, `app_auth_grants`, `app_auth_invitations`, and
`app_auth_audit`. Redis stores hashed opaque token keys for sessions and transient
flows. Provider tokens are not persisted. Database users and invitations have an
environment namespace; Redis keys also bind the configured origin and client ID.
Disabling or revoking a user increments their session version. Re-enabling or
regranting access does not revive old sessions.

## Local development

Install backend dependencies from the lockfile and frontend dependencies normally.
The API and SSR public origin must agree (`AUTH_BASE_URL`, localhost HTTP is
supported); `AUTH_NAMESPACE` must be explicit. `.env.example` contains local-only
placeholders. Provider credentials remain server-side. Real CILogon testing needs
an approved confidential client with the exact `/auth/cilogon/callback` URL and
`openid profile email org.cilogon.userinfo` scopes. Automated tests mock provider
HTTP and use real cryptographic validation, so no provider registration is needed.

Use `APP_ENV=development`, a localhost `AUTH_BASE_URL`, and
`AUTH_EMAIL_DELIVERY=preview` to inspect synthetic email locally. Preview prints
the message rather than contacting an email service. It is prohibited outside
local development. These examples use synthetic recipients:

```bash
make auth-manage AUTH_ARGS='install'
make auth-manage AUTH_ARGS='invite --email member@example.edu --idp urn:example:campus --actor local-maintainer'
make auth-manage AUTH_ARGS='invitations'
make auth-manage AUTH_ARGS='users'
make auth-manage AUTH_ARGS='resend --id INVITATION_UUID --actor local-maintainer'
make auth-manage AUTH_ARGS='revoke-invitation --id INVITATION_UUID --actor local-maintainer'
make auth-manage AUTH_ARGS='revoke --id USER_UUID --actor local-maintainer'
make auth-manage AUTH_ARGS='disable --id USER_UUID --actor local-maintainer'
```

`grant` and `enable` are explicit separate actions. Resending rotates the token
and revokes the old invitation. Delivery failures leave the invitation revoked;
resend to retry. `relay_accepted` means the transport accepted the message, not
that it reached the recipient's inbox. Audit records contain identifiers and
outcomes, never raw invitation links or provider credentials. CLI access requires
trusted database/operator access; there is no public user-management endpoint.

After frontend dependency changes, use `make frontend-reset` for the local Docker
workflow and hard-refresh the browser.

## Browser and API contract

- `/analytics/login` provides institutional sign-in and error/help states.
- `/auth/invite` stages enrollment; `/auth/cilogon/start` is POST-only.
- `/auth/cilogon/callback` completes OIDC; `/auth/logout` is POST-only.
- `/api/v1/auth/session` returns minimal user display data and current permissions.
- Missing/expired sessions yield 401; unauthorized users yield 403; unavailable
  dependencies yield 503. SSR maps missing sessions to the sign-in page.
- Report pages, runtime reports, evidence, and archive downloads require permission.
- Sessions expire absolutely after 24 hours. Logout revokes only the application's
  session; the campus account may remain signed in.

Auth responses are private/no-store. Cookies are host-only, HttpOnly, SameSite=Lax,
and Secure on HTTPS. Callback cookies are forwarded individually through SSR.
Return paths are limited to analytics pages and downloads. Authentication pages
exclude browser analytics and tracing; access logs omit query strings.

## Verification and deployed integration

Run `make test-auth`, `make lint-check`, and the frontend authentication tests,
lint, formatting checks, and build. Check changed `frontend/app` files explicitly,
since standard frontend lint/format scripts primarily cover `src`.
The optional PostgreSQL race tests use `AUTH_TEST_POSTGRES_URL`, require a dedicated
database named `cilogon_auth_test`, and create/drop only temporary test schemas.
They skip when that test URL is absent; never point them at application data.

Dev2 and production use independent clients, credentials, namespaces, memberships,
and invitations. CILogon approval and outbound email service approval are external
prerequisites. Deployed registration, SMTP authorization, proxy/logging validation,
release, pilot-recipient details, and recovery procedures are restricted operations
material. Maintainers must update the restricted operations documentation before
launch; see [deployment documentation](../deploying.md) for the public stub.

Protocol reference: [CILogon OIDC](https://www.cilogon.org/oidc).
