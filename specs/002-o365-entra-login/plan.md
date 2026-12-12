# Implementation Plan: Microsoft 365 (Entra ID) Sign-In with Invite-Only Access

**Branch**: `002-o365-entra-login` | **Date**: 2026-12-11 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/002-o365-entra-login/spec.md`

## Summary

Replace Kiwi TCMS password sign-in with Microsoft Entra ID sign-in, using the same model
as Hourglass:

- **Sign-in**: Azure Container Apps built-in authentication (Easy Auth) signs people in.
  The app trusts the `X-MS-CLIENT-PRINCIPAL` headers only while a probe of
  `{public URL}/.auth/login/aad` confirms that Easy Auth is on.
- **Access** is invite-only:
  - Administrators invite people through Microsoft Graph, called with the Container App's
    managed identity, so there are no secrets.
  - People are linked by tenant and object id.
  - The first administrator comes from `LUMIN8_BOOTSTRAP_ADMIN_OID`.
- **API**: stays outside Easy Auth and accepts passwords only for admin-created service
  accounts. These have generated passwords, expiry dates and per-address throttling, so
  existing automation clients work unchanged.
- **Local development** uses `LUMIN8_AUTH_MODE=dev`, which is refused in production
  builds.

The work is delivered as a new removable overlay app, `plugins/lumin8_auth`. It is
registered through the `kiwitcms.plugins` entry point (URLs, menu, app) and wired by
`plugins/tcms_settings_dir/lumin8_auth.py` (backends, middleware, registration off). A
setup script, `plugins/lumin8_deploy/entra-auth-setup.sh`, does the Azure side. There are
no edits under `tcms/`. Details: [research.md](research.md).

## Technical Context

**Language/Version**: Python 3.14 (Docker image), 3.13+ locally; Django 6.1.4 (upstream)
**Primary Dependencies**:
- `azure-identity==1.27.1`, already pinned by 001, for the managed-identity Graph token;
- `requests`, already installed through `azure-core`, now declared explicitly as
  `requests>=2.32,<3`;
- upstream `django-modern-rpc` (`Auth.login`) and `django-guardian` backend (kept).

There is no MSAL, no OIDC library and no Graph SDK (research R1, R4).

**Storage**: the existing Kiwi database. New overlay tables have their own migrations:
`DirectoryLink`, `Invitation`, `AccessRecord`, `ServiceAccount`, `ApiLoginFailure` and
`ApiLoginBlock` ([data-model.md](data-model.md)). Upstream schema is unchanged.

**Testing**: the Django test runner,
`./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings`. Tests use:
- a `FakeGraphClient`, a patched probe and a principal-header builder;
- the real `/json-rpc/` and `/xml-rpc/` endpoints for API rules;
- an optional `tcms-api` contract test on a `LiveServerTestCase` (FR-025c).

**Target Platform**: Linux container (`pub.kiwitcms.eu/kiwitcms/kiwitcms` base plus the
overlay image) on Azure Container Apps with built-in authentication. Local: `runserver`
in dev mode.

**Project Type**: Web application (Django monolith) plus an overlay Django app and an
operator shell script.

**Performance Goals**:
- Per-request identity check: one indexed query (link join user), plus a cached probe
  (300 s).
- Directory suggestions in under 2 s at p95 (SC-005): 1.5 s Graph timeout, 250 ms
  debounce.
- Bulk invite of 200 accounts in under 10 min (SC-010): batches of 20, about 2 min in
  total.
- First sign-in in under 1 min, and in under 10 s afterwards (SC-001).

**Constraints**:
- No edits under `tcms/`.
- No secrets anywhere: Easy Auth uses the ID-token flow with no client secret, and Graph
  uses the managed identity (SC-007).
- Fail closed when the probe is not "on" (FR-002).
- Each bulk batch stays under 30 s, because upstream uWSGI `harakiri=30` (001 R8a) is
  left unchanged.
- No tokens or principal blobs in logs (FR-026).

**Scale/Scope**: up to a few hundred people and tens of service accounts per
deployment; a single tenant; one or more Container App replicas, so throttle state lives
in the DB (research R8).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- [x] **New code lives in an overlay under `plugins/lumin8_*`.** Overlay files added:
  - `plugins/lumin8_auth/`: the app; see Project Structure.
  - `plugins/tcms_settings_dir/lumin8_auth.py`: settings glue.
  - `plugins/lumin8_deploy/entra-auth-setup.sh`: the operator script.

  Edits to existing overlay files:
  - `plugins/pyproject.toml`: the `kiwitcms.plugins` entry point, a `requests`
    dependency and package data.
  - `plugins/lumin8_kiwitcms.Dockerfile`: `ENV LUMIN8_PRODUCTION_BUILD=1`. This is the
    overlay's own install file, named by the constitution's Technical Constraints, and
    the line only configures the overlay it installs; no upstream Docker or helm file is
    touched (see Complexity Tracking).
- [x] **`tcms/` files touched: zero.** Upstream files used as they are:
  `tcms/rpc/api/auth.py` (`Auth.login`), `tcms/kiwi_auth/urls.py` (registration hidden
  through the `REGISTRATION_ENABLED` setting), `tcms/core/forms/fields.py`,
  `tcms/signals.py` and `etc/nginx.conf`.
- [x] **Extension points (Principle II)**:
  1. Settings override in `plugins/tcms_settings_dir/lumin8_auth.py`, which sets
     `AUTHENTICATION_BACKENDS`, `MIDDLEWARE` and `REGISTRATION_ENABLED` through
     `lumin8_auth.conf.apply`.
  2. Template `{% extends "base.html" %}` for the overlay pages.
  3. The `kiwitcms.plugins` entry point, for the app, the `^lumin8_auth/` URLs and the
     "Access" menu item (upstream appends plugin items to the last menu, MORE).
  4. Overlay views that use upstream models (`auth.User`, `auth.Group`).

  Stock password pages are taken over by middleware redirects, not by URL overrides. The
  backends subclass Django's public `ModelBackend`. Nothing is monkey-patched.
- [x] **Theme tokens / overlay removable**: the pages use stock PatternFly classes only,
  with no new CSS and no hard-coded values. `LUMIN8_AUTH_MODE=off` (or no settings file)
  restores stock sign-in exactly. Removal steps are in research R14 and quickstart §6.
- [x] **UX acceptance criteria defined**:
  - spec Stories 1–7 and SC-001–SC-010;
  - states: no-access (403), sign-in unavailable (503), signed-out page, directory down
    (fallback to email only), Graph rejection reason, show-once password, expiring-soon
    flag, bulk progress and summary;
  - pages are keyboard-usable: native form controls, and the typeahead is an ARIA
    combobox.
- [x] **Overlay tests added; upstream tests unchanged**: tests live in
  `plugins/lumin8_auth/tests/`. The upstream suite runs with mode `off`, its default.
- [x] **Reversibility (Principle V)**: every new table is overlay-owned with its own
  migrations. Upstream tables only receive ordinary data writes (users, groups,
  `is_active`). Removal: mode `off`, `changepassword` for people who need a password, and
  optionally `migrate lumin8_auth zero`.

**Gate result: PASS. No violations.**

**Post-design re-check (after Phase 1): PASS.** The contracts add:
- no `ROOT_URLCONF` override, so the design composes with `lumin8_storage` (001 design
  note 11);
- no upstream schema change;
- no change to RPC contracts. `Auth.login` keeps its signature and error, and only the
  set of accounts it accepts narrows, through a settings-level backend swap.

The upstream permission model is unchanged: groups and `Administrator` are used as they
are.

## Project Structure

### Documentation (this feature)

```text
specs/002-o365-entra-login/
├── plan.md              # this file
├── research.md          # Phase 0: decisions R1–R16
├── data-model.md        # Phase 1: DirectoryLink, Invitation, AccessRecord, ServiceAccount, throttle tables
├── quickstart.md        # Phase 1: dev loop, tests, environment setup, verification, rollback
├── contracts/
│   ├── configuration.md        # env vars, activation rules, refusal messages, Easy Auth settings
│   ├── http.md                 # path classes, web/API behaviour, admin pages, JSON endpoints
│   ├── management-commands.md  # bulk invite, service accounts, recovery, check
│   └── setup-script.md         # entra-auth-setup.sh stages and steps
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks, not created here)
```

### Source Code (repository root)

```text
plugins/lumin8_auth/                         # overlay Django app (new)
├── __init__.py
├── apps.py                          # AppConfig (no DB access in ready())
├── permissions.py                   # is_service_account, is_administrator, admin_required
├── conf.py                          # AuthConfig + apply(scope, environ): pure, validates, rewires settings
├── principal.py                     # parse X-MS-CLIENT-PRINCIPAL → Principal(tid, oid, name, email)
├── probe.py                         # Easy Auth probe with per-process TTL cache
├── graph.py                         # GraphClient: token via azure-identity, lookup/search/invite; error types
├── models.py                        # DirectoryLink, Invitation, AccessRecord, ServiceAccount, ApiLoginFailure, ApiLoginBlock
├── migrations/0001_initial.py
├── services.py                      # claim_or_refuse(), bootstrap, invite/resend/cancel, bulk_invite, set_access,
│                                    #   change_groups, last-admin guard, service-account create/rotate/disable/delete
├── backends.py                      # EntraBackend, ServiceAccountBackend (ModelBackend subclasses)
├── throttle.py                      # client_address(), is_blocked(), record_failure()
├── middleware.py                    # IdentityMiddleware: path classes, probe gate, web identity, dev user, API session checks,
│                                    #   stock password-page redirects, logout
├── audit.py                         # audit(event, **fields) → logger "lumin8_auth.audit"
├── forms.py                         # InviteForm, PersonAccessForm, ServiceAccountForm, RotateForm
├── views.py                         # access pages, directory-search JSON, bulk batch JSON, signed-out, no-access
├── urls.py                          # mounted at ^lumin8_auth/ by the kiwitcms.plugins entry point
├── menu.py                          # MORE → "Access" (empty when mode off)
├── settings_devel.py                # tcms.settings.devel + lumin8_storage conf (if installed) + lumin8_auth conf
├── templates/lumin8_auth/           # access.html, invite.html, person.html, bulk_invite.html, service_account*.html,
│                                    #   password_once.html, no_access.html, unavailable.html, signed_out.html
├── static/lumin8_auth/js/access.js  # typeahead combobox, bulk batches
├── management/commands/
│   ├── lumin8_bulk_invite.py
│   ├── lumin8_service_account.py
│   ├── lumin8_grant_admin.py
│   ├── lumin8_expire_invitations.py
│   └── lumin8_check_auth.py
├── README.md                        # modes, setup, rollout, known limits (UserField accepts inactive names), removal
└── tests/
    ├── settings.py                  # tcms.settings.test + conf.apply(entra), fake Graph, probe patched
    ├── fakes.py                     # FakeGraphClient, principal_headers() builder
    ├── test_conf.py                 # modes, refusal matrix, prod-build dev refusal (FR-021–023)
    ├── test_principal.py            # parsing, IdP/ID mismatch, foreign tenant
    ├── test_probe.py                # on/off/error, TTL, Host header ignored (FR-002)
    ├── test_signin.py               # Story 1: claim by oid, existing account, refresh, session switch
    ├── test_refusals.py             # Story 2: not invited, removed, foreign tenant, bad principal, probe off
    ├── test_bootstrap.py            # Story 4: bootstrap admin, warning, grant_admin
    ├── test_dev_mode.py             # Story 5: fake user, groups, no probe
    ├── test_password_pages.py       # FR-005 redirects, registration unmounted, logout (FR-006)
    ├── test_api_auth.py             # Story 7: SA ok, person refused, web refused, rotate/disable/expiry, admin-rights refusal,
    │                                #   X-MS headers ignored on API, web session RPC works (FR-025f)
    ├── test_throttle.py             # 10/15 min block, other address ok, XFF hops
    ├── test_invites.py              # Story 3: member/guest, Graph rejection, resend/cancel/expiry, link existing
    ├── test_bulk_invite.py          # eligibility, idempotency, not-invitable, batch JSON, command
    ├── test_access_pages.py         # admin-only, FR-026a fields, last-admin guard, groups, remove/restore, empty states
    ├── test_service_accounts.py     # show-once, expiry flags, Administrator refused, name clash, delete-protected
    ├── test_commands.py             # grant_admin, expire_invitations, check_auth
    ├── test_audit.py                # every event emitted, no secrets/tokens in log output
    └── test_tcms_api_contract.py    # tcms-api client against LiveServer (skipped if not installed)

plugins/tcms_settings_dir/lumin8_auth.py     # 3 lines: from lumin8_auth import conf; conf.apply(globals(), os.environ)
plugins/lumin8_deploy/entra-auth-setup.sh    # az CLI: preflight, app registration, MI, Graph roles, Easy Auth, app settings
plugins/pyproject.toml               # + entry point kiwitcms.plugins: lumin8_auth = "lumin8_auth"; + requests; package data
plugins/lumin8_kiwitcms.Dockerfile   # + ENV LUMIN8_PRODUCTION_BUILD=1
```

**Structure Decision**: The upstream Django monolith is unchanged. This adds one more
overlay app in `plugins/` (`lumin8_auth`), separate from `lumin8_storage` so that each can
be removed on its own. It is wired through the settings glue for behaviour and through the
`kiwitcms.plugins` entry point for URLs and the menu, so that `lumin8_storage` keeps sole
ownership of `ROOT_URLCONF`. The operator script lives in `plugins/lumin8_deploy/`, which
is not a Python package and is not shipped in the image.

## Key Design Notes (for task generation)

1. **`conf.apply` is the only settings entry point.**
   - With mode `off` it changes nothing.
   - It raises `ImproperlyConfigured` naming the variable, never its value.
   - It replaces only `django.contrib.auth.backends.ModelBackend` in
     `AUTHENTICATION_BACKENDS`, keeping `guardian` and any others, and inserts the
     middleware after `AuthenticationMiddleware`.
   - It must not import Django models.
2. **Path classification first.** The middleware decides API, public or web from the
   `request.path` prefix before doing anything else. On API and public paths it never
   reads `X-MS-*` (FR-025f).
3. **Probe** (`probe.is_platform_auth_on()`): the target is only
   `LUMIN8_AUTH_PUBLIC_URL`. It uses `allow_redirects=False` and a 3 s timeout. An "on"
   result is cached for 300 s; "off" or an error for 30 s. A module-level lock stops a
   thundering herd. Tests patch it.
4. **Claim is transactional**: `transaction.atomic()` plus `select_for_update()` on the
   candidate invitation, and the `DirectoryLink` unique constraint as the final guard.
   On `IntegrityError` (two tabs racing), re-read the link and continue.
5. **Account creation on claim**: username = lowercased email, with a `-N` suffix on a
   clash. Call `set_unusable_password()`. Groups = the invitation's groups; when linking
   an existing account, the invitation's groups **replace** the account's groups.
   Create an `AccessRecord`. Never use `DEFAULT_GROUPS` implicitly: the invite form
   pre-fills it.
6. **Backends** subclass `ModelBackend`, so `has_perm`/`get_all_permissions` through
   groups behave exactly like stock. `EntraBackend.authenticate` returns `None`.
   `ServiceAccountBackend.authenticate` checks in this order: API path, block, SA row,
   active, expiry, admin rights, password (research R7). It records failures and logs
   one `api_login_refused` with the reason.
7. **Uniform API error**: every refusal surfaces as upstream's `"Wrong username or
   password"`, because `authenticate` returns `None`. The overlay never raises its own
   RPC errors.
8. **Session checks on API paths**: when `request.user` is a service account with an
   expired password or admin rights, call `logout(request)`. When it is a service
   account, update `last_used_at` at most every 5 min (`update()` with a filter on the
   old value, so there is no extra read).
9. **Last-admin guard** (`services.ensure_admin_remains`): run inside the same
   transaction as the change. Count active non-service-account users that are superusers
   or in `Administrator`, excluding the change being applied. It raises
   `LastAdministrator(PermissionDenied)`. Stock admin pages and the API keep upstream's
   own last-superuser guard; group-only administrators there are a known limit
   (research R16).
10. **Graph errors**: `DirectoryRejected(reason)` and `DirectoryUnavailable`. Views map
    them to form errors and never create rows. The `audit` helper never receives Graph
    response bodies, only the error code.
11. **The bulk invite service** takes a list of user IDs. It re-checks eligibility per
    item and returns a `{sent, skipped, failed}` structure. The command and the batch
    view both call it. The batch view caps the input at 20 IDs.
12. **Dev mode** creates or updates the fake user on first request and applies
    `LUMIN8_DEV_USER_GROUPS` every time, so changing the env var takes effect on
    restart. API rules are the same as production.
13. **Menu** (`menu.py`) is imported at settings time by upstream, so it reads
    `os.environ["LUMIN8_AUTH_MODE"]` directly (no Django settings access). Upstream
    appends plugin items to `MENU_ITEMS[-1]`, which is MORE, visible to everyone;
    non-administrators get 403. The URLs exist in all modes, but the views return 404
    when the mode is `off`.
14. **Composition with `lumin8_storage`**: there is no `ROOT_URLCONF` change. The
    middleware is independent of `StorageUnavailableMiddleware`. `settings_devel` chains
    the storage devel settings when that app is importable.

## Complexity Tracking

No constitution violations, so nothing to justify.

| Decision worth flagging | Why | Simpler alternative rejected because |
|-------------------------|-----|--------------------------------------|
| Middleware redirects for stock password pages instead of URL overrides | Keeps `ROOT_URLCONF` owned by `lumin8_storage`. Entry-point URLs can only mount under `^lumin8_auth/` | Overriding `tcms/kiwi_auth/urls.py` would mean editing upstream or a second `ROOT_URLCONF` |
| Swapping `ModelBackend` for subclasses | The only way to stop people using passwords on `Auth.login` without editing `tcms/rpc/api/auth.py` | Filtering in middleware still lets `authenticate()` succeed, which is fragile |
| DB tables for throttling | Kiwi's cache is per-process LocMem, and there can be several replicas | `django-axes` locks accounts by default and is heavier. A cache-based approach is wrong across workers |
| `ENV LUMIN8_PRODUCTION_BUILD=1` in the overlay Dockerfile | Makes dev mode refuse to start in the image even if someone points it at devel settings (`DEBUG=True`) (FR-022) | Relying on `DEBUG=False` alone leaves that case open; the line sits in the overlay's own install file, so no upstream Docker or helm file changes |
| Active probe on every cache expiry | Required by the spec (FR-002) and matches Hourglass. Container Apps exposes no "auth on" env flag | Trusting headers unconditionally fails open on a misconfigured deployment |
