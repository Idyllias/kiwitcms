# Research: Microsoft 365 (Entra ID) Sign-In with Invite-Only Access

**Feature**: `002-o365-entra-login` | **Date**: 2026-12-11 | **Plan**: [plan.md](plan.md)

Each item: Decision / Rationale / Alternatives considered. Facts about upstream Kiwi TCMS
were checked in this repository; facts about Azure were taken from the platform's
documented behaviour and are re-checked in [quickstart.md](quickstart.md) step 5
against the live environment before rollout.

## R1. Where sign-in happens: platform built-in authentication ("Easy Auth")

**Decision**: Use Azure Container Apps built-in authentication with the Microsoft
provider in front of Kiwi TCMS. Set `unauthenticatedClientAction=RedirectToLoginPage`.
Exclude only the API endpoints (`/json-rpc/`, `/xml-rpc/`) and the overlay's signed-out
page (`/lumin8_auth/signed-out/`). The app reads identity from the
`X-MS-CLIENT-PRINCIPAL` header, which holds base64 JSON with `claims[]`. It takes:
- the object id claim `http://schemas.microsoft.com/identity/claims/objectidentifier`;
- the tenant claim `http://schemas.microsoft.com/identity/claims/tenantid`;
- `name`;
- `preferred_username`, or the email claim when that is present.

It also requires `X-MS-CLIENT-PRINCIPAL-IDP` = `aad`. `X-MS-CLIENT-PRINCIPAL-ID` must equal
the object id claim, and any mismatch is a refusal.

**Rationale**: This matches Hourglass (spec input). No sign-in code or token handling
lives in the app (FR-001). The platform strips client-supplied `X-MS-*` headers on paths
it protects. On **excluded** paths it may pass them through, so the app must never trust
the headers there: every Easy Auth excluded path is classed API or public by the app,
which ignores `X-MS-*` on those classes. The setup script sets both lists from one
`--api-paths` value, `conf` validates the API paths at startup, and quickstart §5 checks
that a forged header on an excluded path signs nobody in. A manual portal edit that
excludes a path the app treats as web would break this; that is the residual risk.

**Alternatives**: `mozilla-django-oidc`, `social-auth-app-django` or MSAL in the app.
These were rejected: each needs a client secret or certificate held by the app,
contradicting FR-001/SC-007, and adds a sign-in UI the spec does not want. They would
only be needed for real Microsoft sign-in on localhost, which the spec covers with dev
mode instead.

## R2. Trusting identity headers only when Easy Auth is really on (FR-002)

**Decision**: An active probe, `lumin8_auth.probe`. The app sends
`GET {LUMIN8_AUTH_PUBLIC_URL}/.auth/login/aad` without following redirects, with a 3 s
timeout. Easy Auth counts as **on** only when the response is `302` and `Location`
starts with `https://login.microsoftonline.com/{tenant}/`.

- The probe target is the configured public URL, never the request's `Host` header, so a
  forged Host cannot point the probe at an attacker's server.
- The result is cached per process. An "on" result lasts 300 s. An "off" or error result
  lasts 30 s, and is re-probed on the next request after that.
- While the result is not "on", every web path gets the "sign-in unavailable" page
  (HTTP 503), nobody is signed in, and `event=identity_untrusted` is logged
  (FR-002, FR-023). This includes requests that carry `X-MS-*` headers.
- If Easy Auth is switched off at runtime, the cache expires within 5 minutes and
  sessions stop being re-validated from headers, which signs people out (edge case
  "platform sign-in switched off later").

**Rationale**: This is the Hourglass rule. A probe on a fixed, configured URL fails
closed.

**Alternatives**: Trusting a platform env var. App Service sets
`WEBSITE_AUTH_ENABLED`, but Container Apps documents no equivalent, so it cannot be
relied on. A shared-secret header injected by the proxy was also rejected: Easy Auth
cannot add custom headers, and it would be a secret.

## R3. Making Easy Auth sign-in work with no secret at all

**Decision**: The Entra app registration enables ID-token issuance. Easy Auth's Microsoft
provider is configured with `clientId`, the tenant issuer
`https://login.microsoftonline.com/{tid}/v2.0` and **no** `clientSecretSettingName`. With
no secret, Easy Auth uses the ID-token flow: it can authenticate users, but it cannot
call downstream APIs on their behalf, which this feature does not need. The sign-in
audience is single tenant (`AzureADMyOrg`). Redirect URI:
`https://{fqdn}/.auth/login/aad/callback`.

**Rationale**: Zero secrets anywhere (SC-007), and nothing to rotate.

**Alternatives**: A client secret stored as a Container App secret. It works, but it is a
secret that expires and needs rotation. Federated credential with managed identity: not
documented for Container Apps Easy Auth at the time of writing. The setup script can
switch to it later without changing the app.

## R4. Calling Microsoft Graph without secrets (invite + people lookup)

**Decision**:
- **Credential**: the Container App's **system-assigned managed identity** gets the Graph
  application roles `User.Invite.All` and `User.ReadBasic.All` through
  `appRoleAssignments` on the Microsoft Graph service principal. This needs Global Admin
  or Privileged Role Admin, which is why the setup operator needs those rights.
- **In the app**: `azure.identity.ManagedIdentityCredential` gets a token for
  `https://graph.microsoft.com/.default`. In dev, `DefaultAzureCredential` is used instead
  (for example, the developer's `az login`). Calls go over plain `requests` with a 1.5 s
  timeout for search and 10 s for invite. All calls sit behind `lumin8_auth.graph.GraphClient`.
- **Graph calls**:
  - Look up a person by address:
    `GET /v1.0/users?$filter=mail eq '{e}' or userPrincipalName eq '{e}'&$select=id,displayName,mail,userPrincipalName`.
    A hit is resolved with no invitation (FR-013). A UPN containing `#EXT#` marks an
    existing guest.
  - Search (FR-012a): `GET /v1.0/users?$search="displayName:{q}" OR "mail:{q}"&$top=10&$select=...`
    with `ConsistencyLevel: eventual`. Double quotes and backslashes in `q` are escaped,
    and searches shorter than 3 characters are refused.
  - Invite (FR-013): `POST /v1.0/invitations` with `{invitedUserEmailAddress,
    invitedUserDisplayName?, inviteRedirectUrl: LUMIN8_AUTH_PUBLIC_URL,
    sendInvitationMessage: true}`. The response's `invitedUser.id` is the guest's object
    id, so the invitation is **resolved to an oid at send time**. "Resend" repeats the
    same POST.
- **Errors**:
  - A Graph 4xx error becomes a `DirectoryRejected(reason)` shown to the administrator
    (FR-019). The reason comes from Graph `error.message`, truncated to 300 characters.
  - A timeout, connection error or 5xx becomes `DirectoryUnavailable`, shown as a retry
    message, and no record is written.
  - Search failure falls back to email-only input (FR-012a).

**Rationale**: This needs no new SDK, because `azure-identity` is already pinned by 001
and `requests` comes with `azure-core`. It is easy to fake in tests and keeps secrets at
zero.

**Alternatives**: `msgraph-sdk` (large, async-first, pulls in kiota). Rejected for 4
endpoints. An app-registration client secret for Graph: rejected (secret).

## R5. Identity, account and invitation matching on each web request

**Decision**: Middleware `lumin8_auth.middleware.IdentityMiddleware`, placed right after
Django's `AuthenticationMiddleware`. On web paths in `entra` mode it runs these steps:

1. Probe gate (R2).
2. Parse the principal (R1). Refuse if the tenant ≠ `LUMIN8_ENTRA_TENANT_ID`.
3. `DirectoryLink(tenant_id, object_id)`:
   - The link exists and its user is active: if the session user differs, run
     `login(request, user, backend=EntraBackend)`. Then refresh name and email when
     they changed (FR-004), and touch `last_seen_at` (at most every 5 min).
   - The link exists but its user is inactive: logout, then show the **no access** page
     (403) (FR-009).
4. No link. Search for a claimable invitation in a single transaction with
   `select_for_update`: a pending, unexpired invitation whose (`tenant_id`, `object_id`)
   equals the principal's (FR-014). There is **no email fallback**. Every invitation is
   resolved to an oid when it is sent (R4: the lookup hit, or `invitedUser.id` from
   `POST /invitations`), and the principal's email comes from `preferred_username`, which
   Microsoft documents as mutable and unverified, so it must never grant access.

   To claim it: link the invitation's `existing_user`, or create a user. Set an unusable
   password, set the invitation's groups, mark the invitation accepted, create the
   `DirectoryLink` and the `AccessRecord`, then `login`.
5. Otherwise, if the oid equals `LUMIN8_BOOTSTRAP_ADMIN_OID`: link
   `LUMIN8_BOOTSTRAP_ADMIN_USERNAME`'s account if that is set, otherwise create one. Make
   it superuser and staff (FR-020, idempotent through the unique link).
6. Otherwise: logout, then show the **no access** page with the signed-in name. No user
   is created (FR-008). Logged as `event=signin_refused`.

**Username for created accounts**: the lowercased email (Kiwi's `UserField` accepts a
username or an email). On a clash, append `-2`, `-3` and so on. The email is never unique
in Django, so a shared email is handled by the explicit link choice (spec edge case).

**Rationale**: The middleware is a settings-level extension point (Principle II.1). A
per-request DB check gives "refused on next request" (FR-009, SC-004) with a cheap
indexed query.

**Alternatives**: Django `RemoteUserMiddleware` with `PersistentRemoteUserMiddleware`.
Rejected: it keys on one header value (username), auto-creates users and cannot express
invitation rules. A custom `RemoteUserBackend`: same problem.

## R6. Removed access = Django `is_active=False`; pickers and notifications (FR-010a)

**Decision**: "Removed" sets `User.is_active=False` and "Restore" sets it to `True`. No
extra status column holds this state, and `AccessRecord` only stores who changed it and
when.

Facts checked in upstream code:
- Notifications already skip inactive users: `tcms/signals.py:243-249`,
  `tcms/testruns/models.py:82-89` and `tcms/testplans/helpers/email.py:17-27`.
- Django's `ModelBackend.get_user` rejects inactive users, so any open session (web or
  API) ends on the next request.
- Stock Kiwi has **no user list picker or user autocomplete**. User fields (manager,
  default tester, assignee, author) are free-text `UserField`s
  (`tcms/core/forms/fields.py`) resolved by username or email. Search pages filter
  records by `…__username__startswith`. So nothing upstream lists users for picking, and
  FR-010a's "hidden" holds by construction.

The overlay's own invite and access pages exclude inactive users wherever they suggest
existing accounts.

**Known limit**: typing an inactive user's exact username into a stock `UserField` is
still accepted. Blocking that needs an edit to `tcms/core/forms/fields.py` (Principle I),
so it is left as is and documented in the overlay README.

**Alternatives**: A separate "removed" flag plus a custom manager. Rejected: upstream
already honours `is_active`, and a manager swap would be monkey-patching.

## R7. Passwords: only service accounts, only on the API (FR-025, 025b, 025f)

**Decision**: Replace `django.contrib.auth.backends.ModelBackend` in
`AUTHENTICATION_BACKENDS` (only in `entra`/`dev` modes) with two subclasses of
`ModelBackend`, so group and permission checks keep working unchanged:

- `lumin8_auth.backends.EntraBackend`: `authenticate()` always returns `None`. It is only
  used as the `backend=` for `login()` from the middleware.
- `lumin8_auth.backends.ServiceAccountBackend`: `authenticate(request, username,
  password)` succeeds only when **all** of these hold:
  1. `request.path` is an API path;
  2. the source address is not blocked (R8);
  3. the user has a `ServiceAccount` row;
  4. `is_active` is true;
  5. the password is not expired;
  6. the user is not a superuser and not in `Administrator`;
  7. the password matches.

  Every failure is logged with a reason and recorded for throttling.

The upstream `Auth.login` RPC (`tcms/rpc/api/auth.py`) calls
`django.contrib.auth.authenticate()` and `login()`, so existing clients such as
tcms-api and the automation plugins work unchanged (FR-025c). The session cookie it
returns is the same mechanism as before.

Sessions created by stock `ModelBackend` before the switch name a backend path that is no
longer listed, so Django drops them. Everyone is signed out at the switch, which
satisfies the clean switch (FR-016b).

**On API paths**: `X-MS-*` headers are ignored. The user comes only from the Django
session, created by `Auth.login` or by the web sign-in for the browser UI's own RPC calls
(FR-025f). The middleware also logs out a service-account session whose password has
expired or whose account was made an administrator.

**On web paths**: the user always comes from the principal (R5), so a service-account
session cookie on a web path is replaced or refused (FR-025b).

**Rotation** sets a new password. Django's session auth hash then ends existing sessions
of that service account (Story 7 #4). Disabling (`is_active=False`) ends them through
`get_user`.

**Accepted risk**: the stock `User.update` RPC lets a signed-in service account change its
own password without going through the overlay, so the expiry clock is not reset. Only
holders of the current secret can do this, and expiry still applies from the last
overlay rotation. This is documented, and not patched (Principle I).

**Alternatives**: API tokens, which tcms-api does not support (this would break
FR-025c). Leaving `ModelBackend` in place and filtering in middleware was rejected:
`authenticate()` would still succeed for people, which is fragile.

## R8. Per-address API login throttling (FR-025e)

**Decision**:
- **Storage**: overlay tables `ApiLoginFailure(address, username, at)` and
  `ApiLoginBlock(address unique, blocked_until)`, shared across uWSGI workers and
  replicas. Kiwi's cache is per-process `LocMemCache`, so it cannot hold this.
- **On a failure**: insert a row, then count the rows for that address in the last
  15 min. At ≥ 10, upsert a block until now + 15 min and log `event=api_address_blocked`.
  Delete rows older than 15 min on each insert.
- **Before checking credentials**: a live block refuses the login without touching the
  account.
- **Source address**: read from `X-Forwarded-For`, taking the entry that is
  `LUMIN8_AUTH_TRUSTED_PROXY_HOPS` from the right (default `1`: the Container Apps ingress
  appends the real client address). Fall back to `REMOTE_ADDR`.
  - The stock nginx passes request headers through uwsgi, but sets only `X-Real-IP` for
    proxying. `REMOTE_ADDR` there is the ingress peer, so XFF is required.
  - Values that are not valid IPs are treated as `REMOTE_ADDR`.

**Rationale**: Matches the clarified rule exactly, needs no new infrastructure, and
cannot lock accounts.

**Alternatives**: `django-axes`. Rejected: it locks by username or combination by default,
adds middleware and models, and is more than needed. The cache-based approach was
rejected: locmem is per-process.

## R9. Clean switch, modes and refusing dev mode in production (FR-016b, FR-021–023)

**Decision**: `LUMIN8_AUTH_MODE` takes one of three values.

| Value | Behaviour |
|-------|-----------|
| unset or `off` | Stock Kiwi password login. The overlay only provides its models and CLI commands. Access pages are hidden. |
| `entra` | R1–R8 |
| `dev` | Fake user |

`conf.apply` (pure, the same pattern as 001) raises `ImproperlyConfigured` naming the
variable when:
- `dev` is set and the build is production: `LUMIN8_PRODUCTION_BUILD=1`, baked into the
  overlay image by `plugins/lumin8_kiwitcms.Dockerfile`, or `DEBUG` is false (FR-022);
- `entra` is missing `LUMIN8_ENTRA_TENANT_ID` or `LUMIN8_AUTH_PUBLIC_URL`, or the URL is
  not https;
- a GUID setting is malformed.

In `entra` and `dev`, `conf.apply` also:
- sets `REGISTRATION_ENABLED=False`;
- swaps the backends (R7);
- adds the middleware.

The middleware sends these paths to sign-in or the signed-out page in place of stock
password pages (FR-005): `/accounts/login/`, `/accounts/register/`,
`/accounts/passwordreset/…`, `/admin/login/` and `/admin/password_change/`.

**Dev mode** signs every web request in as `LUMIN8_DEV_USER_EMAIL`, in groups from
`LUMIN8_DEV_USER_GROUPS` (comma-separated, default `Tester`), creating the user if
missing. API rules match production (spec assumption).

`entra` with a failing probe admits nobody (FR-023).

**Rationale**: There is no setting in which both web password login and Microsoft
sign-in work. With mode `off` the overlay is inert apart from its tables and commands, so
removal is safe (Principle V).

**Alternatives**: A boolean `LUMIN8_ENTRA_ENABLED` plus a separate dev flag. Rejected:
two flags allow invalid combinations.

## R10. Sign-out (FR-006)

**Decision**: Kiwi's own `LogoutView` keeps handling `/accounts/logout/`. It accepts POST
only (GET gets its stock 405), runs the stock CSRF check and calls `logout()`. The
middleware does not intercept the request; it only rewrites the redirect in the response,
from the stock `next_page` (`/accounts/login/`) to
`/.auth/logout?post_logout_redirect_uri=/lumin8_auth/signed-out/`. In dev mode, where
`/.auth/` does not exist, it rewrites to `/lumin8_auth/signed-out/`. The signed-out page is
excluded from Easy Auth and needs no identity. Its "Sign in again" link goes to `/`,
which triggers Microsoft sign-in.

**Rationale**: This ends both the Kiwi session and the platform session. The excluded
landing page prevents an instant silent re-login loop.

**Alternatives**: Redirecting to `/`. Rejected: Easy Auth would immediately re-sign the
user in through Microsoft single sign-on, which looks like sign-out failed.

## R11. Administration UI: plugin entry point, stock look

**Decision**:
- **Registration**: `lumin8_auth` is registered under the `kiwitcms.plugins` entry point
  in `plugins/pyproject.toml`. Upstream then adds it to `INSTALLED_APPS`, mounts
  `^lumin8_auth/` URLs and appends `menu.MENU_ITEMS` to the **last** top-level menu,
  which is `MORE` (`MENU_ITEMS[-1]`; `tcms/settings/common.py:423,491`,
  `tcms/urls.py:63`). `menu.py` returns `[(_("Access"), "/lumin8_auth/access/")]` only
  when the mode is not `off`. Upstream menus have no per-user filtering, so everyone sees
  the item and non-administrators get 403 when they open it.
- **Templates**: `{% extends "base.html" %}` with stock PatternFly classes and no new
  CSS, so no new tokens are needed (Principle III).
- **Script**: one ES module, `lumin8_auth/static/lumin8_auth/js/access.js`, served from
  `/static/` and allowed by the stock CSP `script-src 'self'`. It handles the directory
  typeahead (250 ms debounce, ≥ 3 characters) and bulk-invite batching. It calls
  overlay JSON views, not RPC.
- **Access check**: superuser, or member of `Administrator` (FR-018), applied with
  `user_passes_test`. Non-admins get 403.

**Rationale**: Principle II.3. No `ROOT_URLCONF` override, so it composes with
`lumin8_storage` (001 design note 11).

**Alternatives**: Django admin `ModelAdmin` pages. Rejected: the invite flow, typeahead,
show-once password and bulk progress don't fit admin forms, and admin has no "last
administrator" guard.

## R12. Bulk invite and the 30 s request limit (FR-016a, SC-010)

**Decision**: One service, `lumin8_auth.services.bulk_invite(users, actor)`, with two
callers:

1. Management command `lumin8_bulk_invite` (`--list`, `--exclude`, `--dry-run`, `--yes`).
   It works in mode `off`, before the switch (FR-016b), from
   `az containerapp exec … -- /Kiwi/manage.py lumin8_bulk_invite`, where the managed
   identity is available.
2. The web page. It lists eligible accounts and posts selected IDs in **batches of 20**
   from `access.js`, showing progress and an accumulated summary of sent, skipped and
   failed with reasons.

At about 0.5 s per Graph call, a batch takes about 10 s, under uWSGI `harakiri=30` (001
R8a). 200 accounts take about 2 min (SC-010).

**Eligible accounts**: active, not a service account, no `DirectoryLink`, no pending or
accepted invitation. Accounts with no valid email are listed as not invitable.

**Rationale**: The constraint in upstream uWSGI settings is left unchanged.

**Alternatives**: A background thread or task queue. Rejected: Kiwi has no worker, and
threads die with uWSGI reloads.

## R13. Audit logging (FR-026)

**Decision**: Logger `lumin8_auth.audit` writes one line per event to stdout, which the
container platform collects:
`event=<name> actor=<username|oid|-> target=<...> ip=<addr> detail=<...>`.

- **Events**:
  - `signin`, `signin_refused`, `identity_untrusted`;
  - `invite_sent`, `invite_accepted`, `invite_cancelled`, `invite_expired`,
    `invite_resent`;
  - `groups_changed`, `access_removed`, `access_restored`;
  - `sa_created`, `sa_rotated`, `sa_disabled`, `sa_enabled`, `sa_deleted`;
  - `api_login`, `api_login_refused` (with reason: `not_service_account`, `expired`,
    `disabled`, `bad_password`, `admin_rights`, `blocked`), `api_address_blocked`;
  - `bootstrap_admin_linked`, `last_admin_protected`.
- **Never logged**: tokens, the raw principal blob, passwords or Graph responses.
- **Expiry**: `invite_expired` is emitted lazily when a pending invitation is first seen
  past `expires_at` (list view, claim attempt or `lumin8_expire_invitations`).

**Alternatives**: A DB audit table. Out of scope (FR-026b).

## R14. Overlay removal (Principle V, spec assumption)

**Decision**: All new tables belong to `lumin8_auth` and have their own migrations.
Upstream tables only get ordinary data writes:
- `auth_user`: new rows, `is_active`, names and email, unusable passwords;
- `auth_user_groups`: group membership.

There are no schema changes. To remove the overlay:
1. Set `LUMIN8_AUTH_MODE=off`, or drop the settings file.
2. Disable Easy Auth (setup script `--disable`).
3. Operators set passwords with `./manage.py changepassword` where needed.
4. Optionally `./manage.py migrate lumin8_auth zero` before uninstalling the package.

The README documents this.

## R15. Testing approach

**Decision**:
- **Runner**: `./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings`, the
  same pattern as 001.
- **Fakes**: `FakeGraphClient`, injected through the `LUMIN8_GRAPH_CLIENT` dotted path,
  and a patched probe.
- **Principal headers**: built by a helper that base64-encodes claims.
- **RPC tests**: the real `/json-rpc/` endpoint, called with `Auth.login`, the way
  tcms-api calls it.
- **Contract test for FR-025c**: run `tcms_api`'s `TCMS` client against the
  `LiveServerTestCase`. It is skipped if `tcms-api` is not installed.
- **Upstream tests** run unchanged with mode `off`.

**Alternatives**: Mocking `requests`. Rejected in favour of the fake client, because it
keeps the tests readable.

## R16. Keeping the last administrator (FR-011)

**Decision**: The guard lives only in the overlay services
(`services.ensure_admin_remains`), which every overlay page and command calls inside its
own transaction. On upstream paths the overlay adds nothing, and relies on what upstream
already enforces:

- Kiwi's user admin refuses to deactivate or delete the last **superuser**
  (`tcms/kiwi_auth/admin.py:72,225`, through `would_remove_last_superuser` in
  `tcms/utils/user.py:42`).
- The `User.deactivate` RPC does the same (`tcms/rpc/api/user.py:220`). `User.update`
  only edits names and the caller's own password, and `User.join_group` only adds groups,
  so neither can remove an administrator.

**Known limit**: an administrator who holds rights only through the `Administrator`
group can still be removed on stock admin pages or by `User.deactivate`, even when they
are the last administrator. The bootstrap administrator is a superuser, so the
upstream guard normally keeps at least one administrator. Recovery is
`lumin8_grant_admin`. Upstream `deactivate()` also clears `is_superuser`, `is_staff`, the
password and individual permissions, so restoring someone on the overlay page after a
stock deactivation does not bring back their administrator rights; the administrator
re-adds the group. Both points go in the overlay README.

**Rationale**: Principle II lists the integration mechanisms the overlay may use, and
signal receivers on upstream models are not among them. Upstream already covers the
riskiest case (the last superuser), so the remaining gap does not justify a constitution
change.

**Alternatives**: Signal receivers (`pre_save`, `m2m_changed`, `pre_delete`) on
`auth.User` and `auth.Group`. They would close the gap, but they need a constitution
amendment naming signals as an extension point. Revisit if that amendment is made.
Re-registering upstream `ModelAdmin` classes: rejected as close to monkey-patching.
