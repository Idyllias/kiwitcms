---

description: "Task list for Microsoft 365 (Entra ID) Sign-In with Invite-Only Access"
---

# Tasks: Microsoft 365 (Entra ID) Sign-In with Invite-Only Access

**Input**: Design documents from `specs/002-o365-entra-login/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Included. Constitution Principle V requires overlay tests for new views and
logic, and plan.md lists the test modules. Write each story's tests first and see them
fail before implementing.

**Organization**: Tasks are grouped by user story. All code lives in the overlay app
`plugins/lumin8_auth/` plus `plugins/tcms_settings_dir/lumin8_auth.py` and
`plugins/lumin8_deploy/entra-auth-setup.sh`. **No file under `tcms/` may be edited**
(Constitution I).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on incomplete tasks)
- **[Story]**: US1–US7 from spec.md

## Reference cheat-sheet (read before starting)

- Env vars, activation rules, exact refusal messages, Easy Auth settings: `contracts/configuration.md`
- Path classes, web/API responses, admin pages and JSON shapes: `contracts/http.md`
- Commands, flags, exit codes: `contracts/management-commands.md`
- Setup script stages and steps: `contracts/setup-script.md`
- Models, constraints, state transitions, cross-entity rules: `data-model.md`
- Decisions R1–R16 (probe, claim algorithm, backend swap, throttle, audit events, last-admin scope): `research.md`
- Upstream code reused, never modified:
  - `tcms/rpc/api/auth.py` (`Auth.login` calls `authenticate()` + `login()`);
  - `tcms/kiwi_auth/urls.py` (registration mounted only if `REGISTRATION_ENABLED`);
  - `tcms/core/context_processors.py` (`REQUEST__NONAV` hides the navbar in `base.html`);
  - `tcms/settings/common.py:423,491` and `tcms/urls.py:63` (the `kiwitcms.plugins` entry point).
- **Menu**: upstream appends a plugin's `menu.MENU_ITEMS` to the **last** top-level menu,
  which is `MORE` (`common.py:491`, `MENU_ITEMS[-1]`). The "Access" item therefore appears
  under MORE for everyone, and non-administrators who open it get 403 (research R11).
- `lumin8_storage` owns `ROOT_URLCONF` and includes `tcms.urls`, so entry-point URLs
  (`^lumin8_auth/`) work with or without it. Do not set `ROOT_URLCONF`.
- Read the overlay config only through `lumin8_auth.conf.current()`, never `settings.LUMIN8_AUTH` directly: the app is always installed by the entry point, but the settings glue only runs in product settings, so upstream `tcms.settings.test` and `devel` have no `LUMIN8_AUTH` (Constitution V: upstream tests must still pass).
- Test command: `./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings`

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Overlay skeleton, packaging, wiring file

- [X] T001 Create overlay package skeleton (empty files): `plugins/lumin8_auth/__init__.py`, `plugins/lumin8_auth/migrations/__init__.py`, `plugins/lumin8_auth/management/__init__.py`, `plugins/lumin8_auth/management/commands/__init__.py`, `plugins/lumin8_auth/tests/__init__.py`, plus directories `plugins/lumin8_auth/templates/lumin8_auth/` and `plugins/lumin8_auth/static/lumin8_auth/js/`. `__init__.py` must import nothing from Django (it is imported at settings time by the entry point).
- [X] T002 [P] Edit `plugins/pyproject.toml`:
  - add `"requests>=2.32,<3"` to `dependencies`, with the comment `# lumin8_auth: Microsoft Graph calls`;
  - add `[project.entry-points."kiwitcms.plugins"]` with `lumin8_auth = "lumin8_auth"`;
  - add `[tool.setuptools.package-data]` with `lumin8_auth = ["templates/**/*", "static/**/*"]`.

  Then reinstall with `pip install -e plugins` and confirm that
  `python -c "from importlib.metadata import entry_points; print(entry_points().select(group='kiwitcms.plugins'))"` lists `lumin8_auth`.
- [X] T003 [P] Create `plugins/tcms_settings_dir/lumin8_auth.py` containing only: `import os`, `from lumin8_auth import conf`, `conf.apply(globals(), os.environ)`. The existing Dockerfile already copies `tcms_settings_dir/lumin8_*.py`, so no copy step is needed.
- [X] T004 [P] Edit `plugins/lumin8_kiwitcms.Dockerfile`: add `ENV LUMIN8_PRODUCTION_BUILD=1` after `FROM`, with a comment saying it makes `LUMIN8_AUTH_MODE=dev` refuse to start (FR-022). Update the header comment to mention `lumin8_auth`.
- [X] T005 [P] Create `plugins/lumin8_auth/apps.py` with `Lumin8AuthConfig(AppConfig)`: `name = "lumin8_auth"`, `default_auto_field = "django.db.models.BigAutoField"`, `verbose_name = "Lumin8 access"`. `ready()` does nothing and never touches the DB (the startup warning is done lazily in T055).

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: config, models, principal parsing, probe, Graph interface, backends, middleware skeleton, shared templates, test harness. Every story depends on these.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [X] T006 Implement `plugins/lumin8_auth/conf.py`, part 1. Define a frozen dataclass `AuthConfig` with these fields:
  - `mode`;
  - `tenant_id`, `public_url`, `bootstrap_oid`, `bootstrap_username`;
  - `proxy_hops`;
  - `api_paths` (a tuple);
  - `graph_mi_client_id`, `graph_client`;
  - `dev_email`, `dev_groups` (a tuple);
  - `production_build` (a bool).

  Add `load(environ, debug) -> AuthConfig`, which reads every variable in contracts/configuration.md with its default and validates using the exact messages under "Refusal to start". Every error is `ImproperlyConfigured` and names the variable, never its value.
  - GUIDs: parse with `uuid.UUID`, store as lowercase strings.
  - `LUMIN8_AUTH_PUBLIC_URL`: the scheme must be https, with no path other than `/`, no query and no fragment. Strip any trailing `/`.
  - `LUMIN8_AUTH_TRUSTED_PROXY_HOPS`: an int from 0 to 5.
  - `LUMIN8_AUTH_API_PATHS`: split on commas and strip spaces. Each entry must start and end with `/`, must not be `/` or empty, and must not start with `/accounts/`, `/admin/` or `/lumin8_auth/` (contracts/configuration.md).
  - Dev is refused when `LUMIN8_PRODUCTION_BUILD == "1"` or `debug` is false.
  - In mode `off`, the tenant and URL are optional but still validated when set, because the CLI uses them before the switch (FR-016b).

  No Django model imports.
- [X] T007 Implement `apply(scope, environ)` in `plugins/lumin8_auth/conf.py`:
  - Always set `scope["LUMIN8_AUTH"] = load(environ, scope.get("DEBUG", False))`.
  - In mode `off`, change nothing else.
  - In `entra`/`dev`:
    - set `scope["REGISTRATION_ENABLED"] = False`;
    - build a **new** `AUTHENTICATION_BACKENDS` list. Replace `"django.contrib.auth.backends.ModelBackend"` with `"lumin8_auth.backends.EntraBackend"` and `"lumin8_auth.backends.ServiceAccountBackend"`, and keep every other entry (guardian) in order. If `ModelBackend` is absent, raise `ImproperlyConfigured`;
    - build a **new** `MIDDLEWARE` list with `"lumin8_auth.middleware.IdentityMiddleware"` inserted right after `"django.contrib.auth.middleware.AuthenticationMiddleware"`.

  `apply` must be idempotent: calling it twice must not duplicate entries.

  Also add `current() -> AuthConfig`: returns `settings.LUMIN8_AUTH` when present (so `override_settings` works in tests), otherwise `load(os.environ, settings.DEBUG)` cached per process. Every module (views, permissions, middleware, probe, graph, services, commands) reads config only through it.
- [X] T008 [P] Create `plugins/lumin8_auth/menu.py`. It reads `os.environ.get("LUMIN8_AUTH_MODE", "off")` directly, never `django.conf.settings`, because it is imported while settings load. Define `MENU_ITEMS = [(_("Access"), "/lumin8_auth/access/")]` when the mode is `entra` or `dev`, else `[]`, using `gettext_lazy`.
- [X] T009 [P] Create `plugins/lumin8_auth/audit.py`:
  - logger `lumin8_auth.audit`;
  - `audit(event, *, actor=None, target=None, ip=None, **detail)` writes one INFO line: `event=<name> actor=<username|oid|-> target=<…|-> ip=<…|-> k=v …`;
  - values are quoted when they contain spaces;
  - a guard drops keys named `password`, `token`, `principal`, `authorization` or `secret` (FR-026);
  - module constant `EVENTS` lists every event name in research R13, and `audit()` asserts the name is in it.
- [X] T010 Create `plugins/lumin8_auth/models.py` with `DirectoryLink`, `Invitation`, `AccessRecord`, `ServiceAccount`, `ApiLoginFailure` and `ApiLoginBlock`, with every field, null rule and `on_delete` from data-model.md.
  - `Invitation`:
    - `Status` and `Kind` are `TextChoices`;
    - `groups` is an M2M to `auth.Group`;
    - `tenant_id` and `object_id` are required (not nullable): every invitation is resolved at send time (FR-014, research R5);
    - partial `UniqueConstraint`s: (`object_id`) where status=pending; `Lower("email")` where status=pending; (`existing_user`) where status in (pending, accepted).
  - `DirectoryLink`: `UniqueConstraint(tenant_id, object_id)`.
  - `ApiLoginFailure`: `Index(address, at)`.
  - `ServiceAccount`: `expiring_soon` and `expired` properties (14-day window).
  - `Invitation`: an `is_expired` property.
- [X] T011 Generate `plugins/lumin8_auth/migrations/0001_initial.py` with `./manage.py makemigrations lumin8_auth --settings=tcms.settings.devel` (the entry point installs the app under any settings, so this needs only T002 and T010), then check that `migrate` and `migrate lumin8_auth zero` both run cleanly.
- [X] T012 [P] Create `plugins/lumin8_auth/principal.py`:
  - frozen dataclass `Principal(tenant_id, object_id, name, email)`;
  - exception `BadPrincipal(reason)`;
  - `parse(meta) -> Principal`, which reads `HTTP_X_MS_CLIENT_PRINCIPAL` (base64 JSON with `claims[]` of `{typ, val}`, padding-tolerant), `HTTP_X_MS_CLIENT_PRINCIPAL_IDP` (must be `aad`) and `HTTP_X_MS_CLIENT_PRINCIPAL_ID` (must equal the oid claim).

  Claims: oid from `http://schemas.microsoft.com/identity/claims/objectidentifier`, tenant from `http://schemas.microsoft.com/identity/claims/tenantid`, then `name`, then email from `preferred_username` → `email` → `http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress`. The email is lowercased, and the GUIDs are normalised to lowercase.

  Raise `BadPrincipal` with reasons `missing`, `malformed`, `wrong_idp`, `id_mismatch` or `no_oid`. Never include the blob in the exception text.
- [X] T013 [P] Create `plugins/lumin8_auth/probe.py`:
  - `is_platform_auth_on() -> bool` sends `requests.get(f"{public_url}/.auth/login/aad", allow_redirects=False, timeout=3)`. It is "on" only when the status is 302 and `Location` starts with `https://login.microsoftonline.com/{tenant_id}/`;
  - module-level cache `(result, expires_at)`: 300 s TTL for "on", 30 s for "off" or an error;
  - a `threading.Lock` so only one thread probes at a time;
  - `last_status()` returns a short status string for logs;
  - `reset()` for tests.

  It never uses the request's Host header. The status line is `ERROR` once per 30 s per process, as in contracts/configuration.md "Runtime warnings".
- [X] T014 [P] Create the interface part of `plugins/lumin8_auth/graph.py`:
  - frozen dataclass `DirectoryPerson(id, name, email, guest)`;
  - `class DirectoryRejected(Exception)` with `.reason` truncated to 300 characters;
  - `class DirectoryUnavailable(Exception)`;
  - `get_client()`, which imports `conf.current().graph_client` by dotted path and returns an instance cached per process;
  - a `GraphClient` class whose methods `lookup(email) -> DirectoryPerson | None`, `search(q) -> list[DirectoryPerson]`, `invite(email, display_name) -> DirectoryPerson` and `token_roles() -> set[str]` raise `NotImplementedError` for now (filled in T040).
- [X] T015 [P] Create `plugins/lumin8_auth/backends.py`:
  - `EntraBackend(ModelBackend)`: `authenticate()` always returns `None`;
  - `ServiceAccountBackend(ModelBackend)`: `authenticate()` returns `None` for now (filled in T063).

  Both inherit `get_user`, `has_perm` and `user_can_authenticate` unchanged, so inactive users drop out of sessions on the next request (FR-009).
- [X] T016 [P] Create `plugins/lumin8_auth/permissions.py`:
  - `is_service_account(user)` is a cached `hasattr(user, "serviceaccount")` check;
  - `is_administrator(user)`: active, not a service account, and superuser or in the group named `Administrator`;
  - decorator `admin_required(view)`: raises `Http404` when `conf.current().mode == "off"` and `PermissionDenied` when not `is_administrator(request.user)` (FR-018).
- [X] T017 Create the skeleton of `plugins/lumin8_auth/middleware.py`:
  - class `IdentityMiddleware(get_response)`;
  - `classify(path)` returns `"api"` when the path starts with any `api_paths` prefix, `"public"` for `/lumin8_auth/signed-out/`, else `"web"`;
  - `__call__` dispatches to `_api(request)`, `_public(request)` and `_web(request)`, which pass through for now;
  - helper `_no_access(request, principal, reason)`: `logout(request)`, `audit("signin_refused", actor=oid, reason=…, ip=…)`, then render `lumin8_auth/no_access.html` with status 403 and context `{"principal": principal, "REQUEST__NONAV": True}`;
  - helper `_unavailable(request)`: `logout(request)`, then `audit("identity_untrusted", ip=…)` and render `lumin8_auth/unavailable.html` with status 503 and `REQUEST__NONAV: True`.

  On API and public paths `HTTP_X_MS_*` is never read (FR-025f).
- [X] T018 [P] Create the templates `plugins/lumin8_auth/templates/lumin8_auth/no_access.html` and `plugins/lumin8_auth/templates/lumin8_auth/unavailable.html`. Both `{% extends "base.html" %}` and use PatternFly classes only, with no new CSS.
  - no_access: "You are signed in as {{ principal.name }} ({{ principal.email }})". "You don't have access to Kiwi TCMS. Ask an administrator to invite you." Then a sign-out form that POSTs to `{% url "tcms-logout" %}`.
  - unavailable: "Sign-in is not available. Please try again later." It shows no identity.
- [X] T019 [P] Create `plugins/lumin8_auth/urls.py`: `urlpatterns = []` plus the comment "mounted at ^lumin8_auth/ by the kiwitcms.plugins entry point (tcms/urls.py)". Create `plugins/lumin8_auth/views.py` with module docstring and imports only.
- [X] T020 Create `plugins/lumin8_auth/tests/settings.py`:
  - `from tcms.settings.test import *`;
  - a `TEST_ENVIRON` dict merged over `os.environ`: `LUMIN8_AUTH_MODE=entra`, `LUMIN8_ENTRA_TENANT_ID=11111111-1111-1111-1111-111111111111`, `LUMIN8_AUTH_PUBLIC_URL=https://kiwi.test`, `LUMIN8_GRAPH_CLIENT=lumin8_auth.tests.fakes.FakeGraphClient`, and `LUMIN8_PRODUCTION_BUILD` removed;
  - then `conf.apply(globals(), TEST_ENVIRON)`;
  - plain `StaticFilesStorage` for `staticfiles`, as in `plugins/lumin8_storage/tests/settings.py`.
- [X] T021 Create `plugins/lumin8_auth/tests/fakes.py`:
  - `FakeGraphClient` with a class-level in-memory directory (`add_person(...)`), recorded `invites`, `fail_with(exc)` and `reset()`. It implements `lookup`, `search` and `invite`; `invite` creates a guest with a new uuid4 oid and records the call. `token_roles` returns both roles;
  - `principal_headers(oid, tid=TENANT, name="…", email="…", idp="aad", id_=None) -> dict`, which builds the three `HTTP_X_MS_CLIENT_PRINCIPAL*` META keys;
  - `AuthTestMixin`: `setUp` patches `lumin8_auth.probe.is_platform_auth_on` to return True, resets `FakeGraphClient` and the Graph client cache, and offers helpers `make_user`, `make_admin`, `make_invitation(email, groups, object_id=<new uuid4>, existing_user=None, status="pending")`, `make_link(user, oid)` and `make_service_account(name, groups, expires=…)`, the last returning the user and the password.
- [X] T022 [P] Create `plugins/lumin8_auth/settings_devel.py`: `from tcms.settings.devel import *`. Then, when `importlib.util.find_spec("lumin8_storage")` finds it, call `lumin8_storage.conf.apply(globals(), os.environ)`. Then call `lumin8_auth.conf.apply(globals(), os.environ)`.
- [X] T023 [P] Write `plugins/lumin8_auth/tests/test_conf.py`. Cover:
  - every refusal message in contracts/configuration.md, with each message naming the variable and never echoing its value;
  - mode `off` leaves `AUTHENTICATION_BACKENDS`, `MIDDLEWARE` and `REGISTRATION_ENABLED` unchanged;
  - `entra` swaps only `ModelBackend` and keeps the guardian backend after it;
  - the middleware sits right after `AuthenticationMiddleware`;
  - `apply` twice is idempotent;
  - `dev` is refused with `LUMIN8_PRODUCTION_BUILD=1` and with `DEBUG=False` (FR-022), and allowed with `DEBUG=True`;
  - `menu.MENU_ITEMS` is empty for `off` and has one item for `entra`.
- [X] T024 [P] Write `plugins/lumin8_auth/tests/test_principal.py`. Cover:
  - a valid principal;
  - missing header;
  - bad base64 or JSON;
  - IDP ≠ `aad`;
  - `-ID` ≠ the oid claim;
  - no oid claim;
  - email fallback order;
  - case normalisation;
  - the exception text never contains the blob.
- [X] T025 [P] Write `plugins/lumin8_auth/tests/test_probe.py`, patching `requests.get`. Cover:
  - 302 to the right tenant gives on;
  - 302 to another tenant gives off;
  - 200, a timeout or a connection error give off;
  - TTLs of 300 s and 30 s (freeze time with `unittest.mock.patch("time.monotonic")`);
  - the URL is built only from config: a request with a forged `Host` header never changes the probe target;
  - `allow_redirects=False` and `timeout=3` are passed.

**Checkpoint**: `./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings` passes T023–T025. User-story work can begin.

---

## Phase 3: User Story 1 - Invited person signs in with their Microsoft 365 account (Priority: P1) 🎯 MVP

**Goal**: A person holding a pending invitation signs in through Easy Auth and lands in Kiwi in the invited groups. The account is linked by oid, and the password pages and sign-out behave as described in contracts/http.md.

**Independent Test**: With the probe patched to "on", create a pending invitation in the DB, then send a request with that person's principal headers. The response is 200 and signed in, the invitation is accepted, and a `DirectoryLink` exists. A later request with a changed name or email refreshes the user. `/accounts/login/` redirects, and `/accounts/logout/` redirects to `/.auth/logout…`.

### Tests for User Story 1

- [X] T026 [P] [US1] Write `plugins/lumin8_auth/tests/test_signin.py`:
  - **Claims** (FR-014):
    - a claim by tenant and oid;
    - a principal with the invited email but a different oid does not claim it (no email fallback);
    - the invitation is accepted with `accepted_at` and `accepted_user`;
    - `DirectoryLink` and `AccessRecord` are created, with `invited_by` and `invited_at` copied.
  - **New account**:
    - the username is the lowercased email, with `-2` added on a clash;
    - the password is unusable;
    - groups are exactly the invitation's groups.
  - **`existing_user` invitation** (FR-016): the existing account is linked, its groups are replaced, and its history is kept.
  - **A later sign-in**:
    - is matched by oid even after the email changes in the directory;
    - first/last name and email are refreshed (FR-004);
    - `last_seen_at` is touched at most once per 5 min.
  - **The session**: the session user follows the principal; a different principal on the same session switches user.
  - **Concurrency**: a simulated concurrent claim (`IntegrityError` on `DirectoryLink`) re-reads the link and proceeds.
- [X] T027 [P] [US1] Write `plugins/lumin8_auth/tests/test_password_pages.py`:
  - `/accounts/login/?next=/plan/search/` redirects 302 to `/plan/search/`, and an unsafe `next` such as `https://evil.test/` redirects to `/`;
  - `/accounts/register/`, `/accounts/passwordreset/`, `/admin/login/` and `/admin/password_change/` redirect 302 to `/`;
  - `reverse("tcms-register")` raises `NoReverseMatch` (registration not mounted);
  - POST on `/accounts/logout/` with a CSRF token ends the Django session and redirects 302 to `/.auth/logout?post_logout_redirect_uri=/lumin8_auth/signed-out/`; POST without a token gets 403 (`Client(enforce_csrf_checks=True)`); GET gets the stock 405;
  - `/lumin8_auth/signed-out/` returns 200 to an anonymous client, even with forged `X-MS-*` headers, and nobody is signed in.

### Implementation for User Story 1

- [X] T028 [US1] In `plugins/lumin8_auth/services.py`, add:
  - `username_for(email)`: lowercased email, then `-2`, `-3`… until unused;
  - `refresh_profile(user, principal)`: splits `principal.name` into first and last name on the first space, sets the email, and calls `save(update_fields=…)` only when something changed (FR-004);
  - `touch_link(link)`: an `update()` filtered on `last_seen_at` older than 5 min, or null.
- [X] T029 [US1] In `plugins/lumin8_auth/services.py`, add `claim_invitation(principal) -> User | None`. It runs inside `transaction.atomic()`:
  1. `select_for_update()` the pending invitation that has not expired, matching `tenant_id == principal.tenant_id AND object_id == principal.object_id`. Never match by email (FR-014, research R5).
  2. Take its `existing_user`, or create a user with `username_for`, the email and the name.
  3. `set_unusable_password()`.
  4. `user.groups.set(invitation.groups.all())`.
  5. Create the `DirectoryLink` with tenant and oid.
  6. Create or update the `AccessRecord`, copying `invited_by` and `sent_at`.
  7. Mark the invitation accepted (`accepted_at`, `accepted_user`, `object_id`).
  8. Write `audit("invite_accepted", …)`.

  On `IntegrityError` from `DirectoryLink`, roll back, re-read the link and return its user. Returns `None` when there is nothing to claim.
- [X] T030 [US1] In `plugins/lumin8_auth/services.py`, add `resolve_web_user(principal) -> tuple[User | None, str]`:
  - look up the `DirectoryLink` by (`tenant_id`, `object_id`) with `select_related("user")`;
  - linked and active → `(user, "linked")`;
  - not linked → `claim_invitation`, giving `(user, "claimed")`;
  - otherwise → `(None, "not_invited")`.

  Leave clear hook points for the US2 (removed, foreign tenant) and US4 (bootstrap) branches.
- [X] T031 [US1] Implement the `_web` happy path in `plugins/lumin8_auth/middleware.py`:
  1. The probe gate: if `probe.is_platform_auth_on()` is false, return `_unavailable(request)`.
  2. `principal.parse(request.META)`.
  3. `services.resolve_web_user(principal)`.
  4. When the user is found and `request.user.pk != user.pk`, call `login(request, user, backend="lumin8_auth.backends.EntraBackend")` and `audit("signin", …)`.
  5. Call `refresh_profile` and `touch_link`.
  6. Call `get_response`.

  Any other outcome calls `_no_access(request, principal, reason)`. The probe gate is part of US1 because trusting headers without it fails open.
- [X] T032 [US1] In `plugins/lumin8_auth/middleware.py`, add the stock password-page takeover. It runs before identity resolution on web paths:
  - `/accounts/login/` → redirect to `next` when `url_has_allowed_host_and_scheme(next, allowed_hosts={request.get_host()}, require_https=…)` and `next` starts with `/`, else to `/`;
  - `/accounts/register/`, the `/accounts/passwordreset/` prefix, `/admin/login/` and the `/admin/password_change/` prefix → redirect to `/`;
  - `/accounts/logout/` is **not** intercepted: upstream `LogoutView` runs, with its CSRF check and `logout()`. On the way out, when `request.path` is the logout path and the response is a redirect, set `Location` to `/.auth/logout?post_logout_redirect_uri=/lumin8_auth/signed-out/` (FR-006), or to `/lumin8_auth/signed-out/` in dev mode. Identity resolution is skipped on the logout path.

  Keep the prefixes in one module constant (FR-005).
- [X] T033 [P] [US1] Add a `signed_out` view in `plugins/lumin8_auth/views.py`: GET, anonymous, renders `lumin8_auth/signed_out.html` with `REQUEST__NONAV: True` and a "Sign in again" link to `/`. In `plugins/lumin8_auth/urls.py`, add `path("signed-out/", views.signed_out, name="lumin8-auth-signed-out")`. Create `plugins/lumin8_auth/templates/lumin8_auth/signed_out.html`, which extends `base.html` and uses PatternFly classes only.

**Checkpoint**: US1 tests pass. A pre-seeded invitation can be claimed and used. MVP sign-in works end to end with a patched probe.

---

## Phase 4: User Story 2 - Uninvited or removed people are refused (Priority: P1)

**Goal**: Anyone who is not invited, was removed, comes from another tenant, sends a bad principal, or arrives while the probe is not "on" gets the no-access page (403) or the unavailable page (503). No account is created and the reason is logged.

**Independent Test**: Send principal headers for an uninvited oid: 403 no-access with the signed-in name, and the `User` count is unchanged. Deactivate a linked user and repeat: 403. Patch the probe to "off" and send forged headers for an admin oid: 503, with `identity_untrusted` logged.

### Tests for User Story 2

- [X] T034 [P] [US2] Write `plugins/lumin8_auth/tests/test_refusals.py`:
  - **Uninvited** → 403. The page shows the name and email, there is no navbar (`id="navbar"` absent), no `User` row is created, and `signin_refused reason=not_invited` is logged (FR-007, FR-008, SC-002).
  - **Linked user with `is_active=False`** → 403 with `reason=removed`, and the existing session is ended (FR-009, SC-004).
  - **Foreign tenant** → 403 `reason=foreign_tenant`.
  - **Bad principal** (each `BadPrincipal` reason) → 403 `reason=bad_principal`.
  - **Probe off**:
    - forged headers for a linked admin's oid → 503, nobody is signed in, an existing session is ended, and `identity_untrusted` is logged (FR-002, FR-023, SC-003);
    - after the probe turns off, an existing signed-in session is ended on the next web request (edge case "platform sign-in switched off later").
  - **Invitations that cannot be claimed**:
    - one sent to `a@x.test` is not claimed by a principal with email `b@x.test` (Story 2 #4);
    - a principal whose email equals the invited address but whose oid differs from the invitation's `object_id` cannot claim it;
    - cancelled and expired invitations are not claimable, and the expired one is marked `expired` lazily, with `invite_expired` logged.
  - **The sign-out button** on the no-access page works.

### Implementation for User Story 2

- [X] T035 [US2] Extend `resolve_web_user` in `plugins/lumin8_auth/services.py`:
  - a tenant ≠ `conf.current().tenant_id` gives `(None, "foreign_tenant")`;
  - a link whose user is inactive gives `(None, "removed")`;
  - in `claim_invitation`, expired pending candidates (`expires_at <= now`) are first moved to `expired`, with `audit("invite_expired")` for each, and are never claimed. Add the helper `expire_due(queryset)` for this; it is reused by T045 and T051.
- [X] T036 [US2] Complete the refusal mapping in `_web` in `plugins/lumin8_auth/middleware.py`:
  - `BadPrincipal` → `_no_access(request, None, "bad_principal")`, and the template copes with a missing principal;
  - `removed`, `foreign_tenant` and `not_invited` → `_no_access` with that reason.

  `_unavailable` also logs the throttled `ERROR` line through `probe` (FR-023). Make sure no code path calls `User.objects.create` outside `claim_invitation` and the bootstrap.

**Checkpoint**: US1 and US2 tests pass. Sign-in is invite-only and fails closed.

---

## Phase 5: User Story 3 - Administrator invites and manages people (Priority: P1)

**Goal**: The access-management pages (People, Invitations), the invite form with directory typeahead, resend and cancel, changing groups, removing and restoring access with the last-admin guard, and bulk invite in the web page (batches of 20) and from the CLI.

**Independent Test**: As an admin (test client with principal headers for a linked superuser):
- invite an address in `FakeGraphClient`'s directory: it becomes a pending member invitation, and no guest invite is recorded;
- invite an outside address: it becomes a pending guest, and the fake recorded one invite;
- a fake rejection shows the reason and creates no row;
- `directory-search?q=ali` returns JSON;
- removing the only admin is refused;
- the bulk batch sends invitations for selected existing accounts, and running it again skips them.

### Tests for User Story 3

- [X] T037 [P] [US3] Write `plugins/lumin8_auth/tests/test_invites.py`:
  - **Member** (directory hit) → `kind=member`, `object_id` set, no Graph invite call (FR-013).
  - **Outside address** → `kind=guest`, Graph invite called with `inviteRedirectUrl=https://kiwi.test`, and `object_id` comes from the response.
  - **`DirectoryRejected`** → the form shows the reason and there is no `Invitation` row (FR-019).
  - **`DirectoryUnavailable`** → a retry message and no row.
  - **Duplicates**: a pending invitation for the same email or oid is refused with a clear message.
  - **Groups** default to `DEFAULT_GROUPS`, and a custom group can be chosen (FR-012).
  - **Link existing account**:
    - only active, unlinked, non-service-account users without another pending or accepted invitation can be chosen (FR-016);
    - two users sharing an email are both offered, and none is picked automatically.
  - **Resend** resets `sent_at` and `expires_at` and calls Graph invite again.
  - **Cancel** sets the status to cancelled, and the invitation can no longer be claimed.
  - **Expiry** after 30 days, through `lumin8_expire_invitations` (FR-017).
  - **Audit**: `invite_sent`, `invite_resent` and `invite_cancelled` are emitted.
- [X] T038 [P] [US3] Write `plugins/lumin8_auth/tests/test_access_pages.py`:
  - **Who can open the pages**: every `/lumin8_auth/access/…` page gives 403 to a Tester and 200 to an Administrator-group member and to a superuser. They give 404 when `settings.LUMIN8_AUTH` has mode `off` (`override_settings`).
  - **People tab** lists every account that is not a service account, linked or not, and shows status (active, removed, or "not linked"), groups, last sign-in, invited by and when, and last change (FR-026a). Removing or restoring an older account with no `AccessRecord` creates one.
  - **Notifications** (FR-010a, regression guard for upstream behaviour): after removing a user who is a `TestRun`'s manager, default tester and CC member, `TestRun.get_notify_addrs()` no longer contains their email; after restoring, it does again.
  - **Group changes** on the person page apply on the next request (FR-009).
  - **Remove and restore**: remove sets `is_active=False`, restore sets it back, and the `AccessRecord` change fields are updated.
  - **Last-admin guard** (FR-011): removing or demoting the only administrator, including yourself, is refused with "At least one active administrator must remain" and logged as `last_admin_protected`.
  - **Directory search**: `q` shorter than 3 characters → 400; a match gives at most 10 results with `state` linked/invited/none; `DirectoryUnavailable` gives `{"results": [], "available": false}`.
  - **Empty states**: with no pending invitations, no people other than the admin, and no service accounts, each tab renders its empty-state text (contracts/http.md) instead of an empty table.
  - **CSRF** is enforced on POST (`Client(enforce_csrf_checks=True)`).
- [X] T039 [P] [US3] Write `plugins/lumin8_auth/tests/test_bulk_invite.py`:
  - **Eligibility**: active, not a service account, not linked, and no pending or accepted invitation. An empty or invalid email is listed as not invitable with its reason (FR-016a).
  - **The batch JSON endpoint**:
    - sends one invitation per id, linked through `existing_user` and keeping the user's current groups;
    - returns `{sent, skipped, failed}`;
    - more than 20 ids → 400;
    - a re-run skips them all with `already_invited`.
  - **Graph failure** for one id → it is listed under failed with its reason, and the others still go through.
  - **The `lumin8_bulk_invite` command**:
    - `--list` prints the table and exits 0;
    - `--exclude` and `--dry-run` write nothing;
    - `--yes` sends;
    - `--actor` sets `invited_by`;
    - exit code 1 when any failed, and 2 when `LUMIN8_ENTRA_TENANT_ID` or `LUMIN8_AUTH_PUBLIC_URL` is missing;
    - it works with mode `off` (FR-016b).

### Implementation for User Story 3

- [X] T040 [US3] Implement the real `GraphClient` in `plugins/lumin8_auth/graph.py`:
  - **Credential**: `ManagedIdentityCredential(client_id=cfg.graph_mi_client_id)`, or `DefaultAzureCredential()` when the mode is `dev`. Use `get_token("https://graph.microsoft.com/.default")` and cache the token until 5 min before `expires_on`. A `requests.Session` with a `Bearer` header.
  - **`lookup(email)`**: `GET https://graph.microsoft.com/v1.0/users?$filter=mail eq '{e}' or userPrincipalName eq '{e}'&$select=id,displayName,mail,userPrincipalName`, with `'` escaped as `''` and a 10 s timeout. `guest` is `"#EXT#" in upn`.
  - **`search(q)`**: refuse `len(q) < 3`. `GET /v1.0/users?$search="displayName:{q}" OR "mail:{q}"&$top=10&$select=…` with the header `ConsistencyLevel: eventual`, `"` and `\` escaped, and a 1.5 s timeout.
  - **`invite(email, display_name)`**: `POST /v1.0/invitations` with `invitedUserEmailAddress`, `invitedUserDisplayName`, `inviteRedirectUrl=cfg.public_url` and `sendInvitationMessage: true`, and a 10 s timeout. It returns `DirectoryPerson(id=invitedUser.id, guest=True)`.
  - **`token_roles()`**: decode the JWT payload, with no signature check, and return its `roles`.
  - **Error mapping**: 4xx → `DirectoryRejected(error.message)`; a timeout, connection error, 5xx or credential error → `DirectoryUnavailable`. Response bodies are never logged.
- [X] T041 [US3] Add to `plugins/lumin8_auth/services.py`:
  - **`ensure_admin_remains(excluding_user=None, removing_admin_rights=False)`**: counts active, non-service-account users with `Q(is_superuser=True) | Q(groups__name="Administrator")`, `.distinct()`, inside the caller's transaction and using `select_for_update`, then subtracts the change being applied. If none would remain, it raises `LastAdministrator` (a subclass of `django.core.exceptions.PermissionDenied`, message "At least one active administrator must remain") and logs `audit("last_admin_protected")`.
  - **`set_access(user, active, actor)`**: wraps the guard, writes `is_active`, updates `AccessRecord.access_changed_at` and `access_changed_by` (`get_or_create` the record for older accounts), and logs `access_removed` or `access_restored`.
  - **`change_groups(user, groups, actor)`**: wraps the guard, sets the groups, updates `AccessRecord` (`get_or_create`), and logs `groups_changed` with the before and after group names.
- [X] T042 [US3] Add to `plugins/lumin8_auth/services.py`:
  - **`invite(email, display_name, groups, existing_user, actor) -> Invitation`**:
    1. Validate the email, and the `existing_user` rules in data-model.md (raise `ValidationError`).
    2. Lowercase the email.
    3. Refuse a duplicate pending invitation by email.
    4. Call `graph.get_client().lookup(email)`. A hit gives `kind=member` with its `object_id` (refuse if that oid is already linked or pending). A miss calls `.invite()` and gives `kind=guest` with `object_id` from the response.
    5. Only after Graph succeeds, create the `Invitation` with `sent_at=now`, `expires_at=now+30d` and the groups.
    6. Log `audit("invite_sent", kind=…)`.

    Graph exceptions propagate and no row is created (FR-019).
  - **`resend(invitation, actor)`**: pending or expired invitations only. Repeat Graph `invite()` for a guest (nothing for a member), set the status back to pending, reset `sent_at` and `expires_at`, and log `invite_resent`.
  - **`cancel(invitation, actor)`**: pending only. Set `cancelled_by` and `cancelled_at`, and log `invite_cancelled`.
- [X] T043 [US3] Add to `plugins/lumin8_auth/services.py`:
  - **`bulk_candidates() -> (eligible, not_invitable)`**: active, not a service account, no `DirectoryLink`, and no pending or accepted `Invitation` with `existing_user`. An empty email, or one failing `EmailValidator`, is not invitable with reason `no_valid_email`.
  - **`bulk_invite(user_ids, actor, dry_run=False) -> dict`**: for each id, re-check eligibility (an ineligible one is skipped with its reason), then call `invite(user.email, user.get_full_name(), user.groups.all(), existing_user=user, actor)`. `DirectoryRejected` and `DirectoryUnavailable` go under failed with their reasons. Returns `{"sent": [...], "skipped": [{"id", "reason"}], "failed": [{"id", "reason"}]}`. With `dry_run`, only `lookup()` is done and nothing is written.
- [X] T044 [P] [US3] Create `plugins/lumin8_auth/forms.py`:
  - **`InviteForm`**:
    - `email` (`EmailField`) and `display_name` (optional);
    - `groups` is a `ModelMultipleChoiceField` over all groups, with the initial value set to the groups named in `settings.DEFAULT_GROUPS`, and at least one required;
    - `existing_user` is a `ModelChoiceField` over active, unlinked, non-service-account users with no pending or accepted invitation, labelled `username — email`, and optional.
  - **`PersonAccessForm`**: `groups`, plus `action` with the choices save, remove or restore.
- [X] T045 [US3] Add to `plugins/lumin8_auth/views.py`, every view decorated with `admin_required`:
  - **`access_index`**: tabs for People (every user without a `ServiceAccount`, with `directorylink` and `accessrecord` joined; no link shows "not linked"), Invitations and Service accounts (the last filled in by US7). It runs `services.expire_due` before listing invitations and uses `select_related` and `prefetch_related` to avoid N+1 queries.
  - **`invite`**: GET and POST with `InviteForm`. On success it adds a message and redirects to the access page. `DirectoryRejected` → a form error with its reason; `DirectoryUnavailable` → the form error "The directory is unavailable. Try again in a minute."
  - **`directory_search`**: GET JSON as in contracts/http.md. It marks each result's `state` from `DirectoryLink` and pending `Invitation`.
  - **`invitation_resend`** and **`invitation_cancel`**: POST only, then redirect.
  - **`person`**: GET and POST with `PersonAccessForm`. `LastAdministrator` → a form error with the exact message.
- [X] T046 [US3] Add to `plugins/lumin8_auth/views.py`:
  - **`bulk_invite_page`** (GET): calls `bulk_candidates()` and renders the eligible accounts with ticked checkboxes, plus the not-invitable ones with their reasons.
  - **`bulk_invite_batch`** (POST, JSON): parses `{"user_ids": [...], "groups_mode": "keep"}`. More than 20 ids, or anything that is not a list of ints, gives 400. Otherwise it returns `JsonResponse(services.bulk_invite(ids, request.user))`.
- [X] T047 [US3] Register these routes in `plugins/lumin8_auth/urls.py`, each with a name prefixed `lumin8-auth-`:
  - `access/`, `access/invite/`, `access/directory-search/`;
  - `access/invitations/<int:pk>/resend/`, `access/invitations/<int:pk>/cancel/`;
  - `access/people/<int:user_id>/`;
  - `access/bulk-invite/`, `access/bulk-invite/batch/`.
- [X] T048 [P] [US3] Create the templates in `plugins/lumin8_auth/templates/lumin8_auth/`: `access.html` (PatternFly nav-tabs for People, Invitations and Service accounts, each a table), `invite.html`, `person.html` and `bulk_invite.html` (a table with checkboxes, a progress bar, a summary area and a "Send invitations" button).
  - Each one `{% extends "base.html" %}` and uses stock PatternFly classes only, with no inline `<script>` and no `style=`.
  - Each one loads `{% static 'lumin8_auth/js/access.js' %}` with `type="module"`.
  - Form controls are native, so the pages work by keyboard.
  - Every table has an empty state (Constitution IV, contracts/http.md): "No people yet", "No pending invitations" with an "Invite someone" link, "No accounts to invite" on the bulk page. Use PatternFly's `blank-slate-pf` block.
- [X] T049 [P] [US3] Create `plugins/lumin8_auth/static/lumin8_auth/js/access.js`, an ES module with no dependencies, written in neostandard style:
  - **Typeahead**: binds to `input[data-lumin8-directory-search]` as an ARIA combobox (`role="combobox"`, `aria-expanded`, `aria-controls` pointing to a `role="listbox"`, `aria-activedescendant`, and arrow, Enter and Escape keys). It waits 250 ms after typing and needs at least 3 characters before fetching `directory-search?q=`. A result fills `email` and `display_name`, and a result with state linked or invited is shown as disabled. While a request is in flight it sets `aria-busy="true"` on the listbox and shows "Searching…". An empty result shows "No matches — type a full email address". When `available:false` it shows "Directory search unavailable — type a full email address". Abort the previous request (`AbortController`) when a new one starts.
  - **Bulk invite**: on `form[data-lumin8-bulk]` submit, it collects the ticked ids, POSTs them in chunks of 20 one after another with the `X-CSRFToken` header taken from the form's hidden input, updates the progress bar, and adds up the sent, skipped and failed counts and reasons in the summary, together with the elapsed time (`performance.now()` from the first batch to the last), so SC-010 can be read off the page.
- [X] T050 [P] [US3] Create `plugins/lumin8_auth/management/commands/lumin8_bulk_invite.py` as in contracts/management-commands.md:
  - `--list`, `--exclude USERNAME…`, `--dry-run`, `--yes` and `--actor USERNAME`;
  - it prints a table of username, email and groups, plus the not-invitable accounts with their reasons;
  - it asks to confirm with `input()` unless `--yes` is given;
  - it calls `services.bulk_invite` and prints `sent=N skipped=N failed=N` followed by one line per skipped or failed account;
  - exit codes 0, 1 and 2. Missing tenant or public URL, or a credential failure, is exit 2 with a message naming the variable or the missing Graph role.
- [X] T051 [P] [US3] Create `plugins/lumin8_auth/management/commands/lumin8_expire_invitations.py`: it calls `services.expire_due(Invitation.objects.filter(status="pending"))` and prints `expired=N`.

**Checkpoint**: US1–US3 pass. A deployment can invite, manage and bulk-migrate people. All P1 work is done.

---

## Phase 6: User Story 4 - First administrator is bootstrapped from configuration (Priority: P2)

**Goal**: The `LUMIN8_BOOTSTRAP_ADMIN_OID` person becomes a superuser on first sign-in without an invitation. Restarts are idempotent, there is a warning when no admin can sign in, and there is a CLI recovery command.

**Independent Test**: With no users and the bootstrap OID set, sign in with that oid: a superuser is created and linked. Sign in again: there is still exactly one user and one link. Sign in with another oid: 403. Run `lumin8_grant_admin --oid X --username u`: `u` is a linked superuser.

### Tests for User Story 4

- [X] T052 [P] [US4] Write `plugins/lumin8_auth/tests/test_bootstrap.py`:
  - **First sign-in** with the bootstrap oid creates a superuser and staff account with an unusable password, a `DirectoryLink` and an `AccessRecord` (with `invited_by` null), and logs `bootstrap_admin_linked` (FR-020).
  - **`LUMIN8_BOOTSTRAP_ADMIN_USERNAME`** set: that existing account is linked and promoted instead.
  - **A second sign-in** gives no duplicates and no change to rights (Story 4 #2).
  - **A foreign tenant** with the bootstrap oid is refused.
  - **Warning**: an empty OID with no active administrator logs the warning once per process, on the first web request (Story 4 #3).
  - **`lumin8_grant_admin`**: `--oid` with `--username` links and promotes; `--oid` alone creates a user; a malformed GUID gives exit 2.

### Implementation for User Story 4

- [X] T053 [US4] In `plugins/lumin8_auth/services.py`, add `bootstrap_admin(principal, username=None, actor="principal") -> User`. Inside `transaction.atomic()`:
  - take the existing account named `username`, or create one with `username_for(principal.email)`;
  - set `is_superuser=is_staff=is_active=True` and an unusable password;
  - create the `DirectoryLink`, or confirm it exists for the same oid;
  - create the `AccessRecord`;
  - log `audit("bootstrap_admin_linked", actor=actor)`.

  In `resolve_web_user`, after the claim, add: if the oid equals `conf.current().bootstrap_oid` and there is no link, call `bootstrap_admin(...)` and return `(user, "bootstrap")`.
- [X] T054 [P] [US4] Create `plugins/lumin8_auth/management/commands/lumin8_grant_admin.py` with `--oid GUID` (required, validated) and `--username NAME`. It uses `conf.current().tenant_id`, and exits 2 if that is missing. It builds a `Principal` with an empty name and email (`--username` or `oid@unknown` as fallback), then calls `services.bootstrap_admin(..., actor="cli")`. It prints the linked username.
- [X] T055 [US4] In `plugins/lumin8_auth/middleware.py`, add a once-per-process check on the first web request in `entra` mode. If no active administrator exists and `bootstrap_oid` is empty, log `WARNING lumin8_auth: no administrator can sign in; set LUMIN8_BOOTSTRAP_ADMIN_OID`. Use a module flag guarded by a lock. Do not query the DB in `AppConfig.ready()`, because Django warns about database access during app initialisation.

**Checkpoint**: A fresh environment can be bootstrapped from configuration alone.

---

## Phase 7: User Story 5 - Developer runs Kiwi TCMS locally without Microsoft sign-in (Priority: P2)

**Goal**: `LUMIN8_AUTH_MODE=dev` signs every web request in as the fake user in the configured groups. The API rules are the same as production, and dev mode is refused in production builds (refusal already covered in T006 and T023).

**Independent Test**: Run with `override_settings(LUMIN8_AUTH=<dev config>)` and the dev email and groups set. `GET /` gives 200 signed in as that user, who is in those groups and was created on first request. Change the groups and the next request reflects them. A person password login on `/json-rpc/` is still refused.

### Tests for User Story 5

- [X] T056 [P] [US5] Write `plugins/lumin8_auth/tests/test_dev_mode.py`:
  - the fake user is created on the first request with an unusable password and the groups from `LUMIN8_DEV_USER_GROUPS`;
  - the special value `superuser` sets `is_superuser`;
  - an unknown group name raises `ImproperlyConfigured("LUMIN8_DEV_USER_GROUPS names a group that does not exist: <name>")` on the first request (contracts/configuration.md, "Errors on first use");
  - POST logout ends at `/lumin8_auth/signed-out/`, not `/.auth/logout`;
  - the groups are re-applied on each request;
  - no probe call is made (assert the patched probe was never called);
  - `X-MS-*` headers are ignored;
  - the API rules are the same (person `Auth.login` refused once US7 lands; mark that test `skipUnless` the backend is implemented, or order it after US7);
  - the stock password pages redirect as in US1.

### Implementation for User Story 5

- [X] T057 [US5] In `plugins/lumin8_auth/middleware.py`, add a `_web` branch for mode `dev`. It skips the probe and the principal entirely and calls `services.dev_user(cfg)`, which:
  - does `get_or_create` with username and email = `dev_email` and an unusable password;
  - resolves `dev_groups`, where `superuser` sets `is_superuser` and `is_staff` and the other names must be existing groups;
  - calls `user.groups.set(...)` only when they differ.

  Then it logs in with `backend="lumin8_auth.backends.EntraBackend"` when the session user differs. Add `dev_user` to `plugins/lumin8_auth/services.py`. The password-page takeover from T032 applies in dev too; logout in dev redirects to `/lumin8_auth/signed-out/` directly, because `/.auth/` does not exist locally.

**Checkpoint**: Local development works with no Azure. `quickstart.md` §1 runs as written.

---

## Phase 8: User Story 7 - Test automation keeps reporting results through the API (Priority: P2)

**Goal**: Only service accounts can authenticate on `/json-rpc/` and `/xml-rpc/` with a password. They have generated show-once passwords, expiry, per-address throttling, admin pages and a CLI. Web sessions still work for the UI's own RPC calls.

**Independent Test**: Create a service account in the Tester group. `Auth.login` through `/json-rpc/` with its password succeeds, and `TestRun.filter` works. A person's username with any password gets "Wrong username or password". A disabled, expired or rotated account (old password) is refused. 10 bad logins from `X-Forwarded-For: 203.0.113.9` block that address, while `198.51.100.7` still logs in.

### Tests for User Story 7

- [X] T058 [P] [US7] Write `plugins/lumin8_auth/tests/test_api_auth.py`, using real `/json-rpc/` POSTs of `Auth.login`, the way tcms-api calls it. Cover:
  - **Accepted**: a service account logs in and can call `TestRun.filter`.
  - **Every refusal** returns the same upstream error text and code, "Wrong username or password", with the reason logged (FR-025, 025b, 025d):
    - a person with or without a link, with a usable password set (`not_service_account`);
    - a disabled account (`disabled`);
    - an expired password (`expired`);
    - a service account added to `Administrator` or made superuser (`admin_rights`);
    - a wrong password (`bad_password`).
  - **Rotation**: the old password is refused, the new one works, and existing sessions of the account end.
  - **Web paths**: a service-account session cookie on a web path does not act as that account (FR-025b).
  - **Header trust on the API** (FR-025f):
    - `X-MS-*` headers on `/json-rpc/` never sign anyone in;
    - a signed-in person's web session can call `/json-rpc/` methods;
    - `authenticate()` called on a non-API path for a valid service account returns `None`.
  - **Session checks**: an expired or admin-flagged service-account session is ended on the next API request; `last_used_at` is updated at most every 5 min.
  - **Switch-over**: a session made with `client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")` (as before the switch) is anonymous on `/json-rpc/` (research R7).
  - **Probe off**: with the probe patched to "off", a person's web session calling `/json-rpc/` is logged out and gets the upstream permission error; a service-account session is unaffected.
- [X] T059 [P] [US7] Write `plugins/lumin8_auth/tests/test_throttle.py`:
  - `client_address()`: with hops=1 it takes the right-most XFF entry; hops=2 takes the second from the right; hops=0 uses `REMOTE_ADDR`; an invalid IP falls back to `REMOTE_ADDR`.
  - Blocking:
    - 9 failures do not block, and the 10th within 15 min logs `api_address_blocked` and blocks;
    - while blocked, valid credentials are refused with `reason=blocked`, and the service account is still active;
    - another address logs in fine;
    - after 15 min (frozen time) the address is unblocked;
    - failure rows older than 15 min are pruned.
- [X] T060 [P] [US7] Write `plugins/lumin8_auth/tests/test_service_accounts.py`:
  - **Create**:
    - creating in the UI shows the password once, and reloading or reopening never shows it again (FR-025a);
    - the password is about 43 characters and is stored only as a hash;
    - the expiry defaults to +365 days and "no expiry" gives null;
    - the `Administrator` group is refused in the form;
    - a name clashing with any existing username is refused.
  - **Change**: disable and enable toggle `is_active`; rotate gives a new password shown once and resets `password_rotated_at` and `password_expires_at`.
  - **Delete**:
    - deleting an account that owns upstream records (for example a `TestRun` with it as manager) gives "Account owns records; disable it instead";
    - deleting an account with no records removes the user and the row.
  - **Access tab flags**:
    - a ⚠ for expiring within 14 days;
    - a flag when the account has admin rights.
  - **Rights**: a non-admin gets 403 on all service-account pages (Story 7 #7). Service accounts can never get a `DirectoryLink` (a model `clean()` or service check).
  - **`lumin8_service_account` CLI**:
    - `create` prints only the password on stdout;
    - `rotate`, `disable`, `enable`, `delete` and `list` work;
    - `--group Administrator` gives exit 2.
- [X] T061 [P] [US7] Write `plugins/lumin8_auth/tests/test_tcms_api_contract.py` using `LiveServerTestCase`, skipped unless `tcms_api` can be imported. It writes a temporary `tcms.conf` pointing at `live_server_url + "/xml-rpc/"` with the service account's credentials, then uses `tcms_api.TCMS().exec` to create a `TestRun` and report an execution status. This proves no client change is needed (FR-025c, SC-009).

### Implementation for User Story 7

- [X] T062 [P] [US7] Create `plugins/lumin8_auth/throttle.py` as in research R8:
  - `client_address(request)` takes the XFF entry `proxy_hops` from the right and validates it with `ipaddress.ip_address`, falling back to `REMOTE_ADDR`;
  - `is_blocked(addr)` returns whether a live `ApiLoginBlock` exists, and lazily deletes expired ones;
  - `record_failure(addr, username)` inserts a row, deletes rows older than 15 min, counts the address's rows in the window, and at 10 or more does `update_or_create` of a block until now + 15 min and logs `api_address_blocked`. It is wrapped in `transaction.atomic()`.
- [X] T063 [US7] Implement `ServiceAccountBackend.authenticate(request, username=None, password=None, **kw)` in `plugins/lumin8_auth/backends.py`, with the checks in this order (research R7):
  1. `request` is present and the path is an API path; otherwise return `None` with no throttling recorded.
  2. The address is not blocked → otherwise `blocked`.
  3. The user exists and has a `ServiceAccount` → otherwise `not_service_account`.
  4. `is_active` → otherwise `disabled`.
  5. The password has not expired → otherwise `expired`.
  6. The user is not a superuser and not in `Administrator` → otherwise `admin_rights`.
  7. `check_password` → otherwise `bad_password`.

  On any failure except `blocked`, call `throttle.record_failure`, then `audit("api_login_refused", reason=…, target=username, ip=…)` and return `None`. On success, `audit("api_login")`, update `last_used_at`, and return the user. Run the hasher even on a missing user (`User().set_password(password)`) to keep the timing uniform, as `ModelBackend` does.
- [X] T064 [US7] Implement `_api` in `plugins/lumin8_auth/middleware.py`. It never reads `X-MS-*`.
  - When `request.user` is authenticated and is a service account: if `expired` or it has admin rights, call `logout(request)`; otherwise update `last_used_at` with `ServiceAccount.objects.filter(pk=…, last_used_at__lt=now-5min)` or null, using `.update(...)`.
  - People's web sessions pass through, except in mode `entra` while `probe.is_platform_auth_on()` (cached) is false: then `logout(request)` (contracts/http.md, FR-002).
- [X] T065 [US7] Add to `plugins/lumin8_auth/services.py`, raising `ValidationError` for refusals and logging `sa_created`, `sa_rotated`, `sa_disabled`, `sa_enabled` and `sa_deleted`:
  - `generate_password()`, which returns `secrets.token_urlsafe(32)`;
  - `create_service_account(name, groups, expires_at, description, actor) -> (user, password)`, which refuses the `Administrator` group, a username that clashes case-insensitively, and superuser or staff;
  - `rotate_service_account(sa, expires_at, actor) -> password`;
  - `set_service_account_active(sa, active, actor)`;
  - `update_service_account(sa, groups, expires_at, actor)`;
  - `delete_service_account(sa, actor)`, which catches `ProtectedError` and raises the message "Account owns records; disable it instead".

  Add a guard in `claim_invitation` and `bootstrap_admin` that refuses to link a user who has a `ServiceAccount`.
- [X] T066 [P] [US7] Add to `plugins/lumin8_auth/forms.py`:
  - `ServiceAccountForm` with `name`, `description`, `groups` (excluding `Administrator`) and `expires`. `expires` is a date field defaulting to today + 365 days, plus a `no_expiry` checkbox;
  - `RotateForm` with `expires` and `no_expiry`.
- [X] T067 [US7] Add to `plugins/lumin8_auth/views.py`, every view decorated with `admin_required`:
  - `service_account_new` (GET and POST);
  - `service_account_detail` (disable, enable, groups, expiry);
  - `service_account_rotate` (POST);
  - `service_account_delete` (POST).

  Creating and rotating render `lumin8_auth/password_once.html` **directly in the POST response**, so the password is never stored in the session or a message and is never re-rendered. The response sets `Cache-Control: no-store`. Add the matching routes in `plugins/lumin8_auth/urls.py`.
- [X] T068 [P] [US7] Create the templates `plugins/lumin8_auth/templates/lumin8_auth/service_account_form.html`, `service_account_detail.html` and `password_once.html`. `password_once.html` shows the password in a read-only input, a copy button (handled in `access.js` through `data-lumin8-copy`) and the warning "This password will not be shown again".

  Fill the Service accounts tab in `plugins/lumin8_auth/templates/lumin8_auth/access.html` with status, groups, last use, created by and when, rotated at, and expires at. Add a ⚠ for `expiring_soon`, a flag when the account has admin rights, and an empty state "No service accounts" with a "New service account" link. Add the copy-button handler to `plugins/lumin8_auth/static/lumin8_auth/js/access.js`.
- [X] T069 [P] [US7] Create `plugins/lumin8_auth/management/commands/lumin8_service_account.py` as in contracts/management-commands.md:
  - subcommands `create NAME [--group G…] [--expires YYYY-MM-DD|never] [--description]`, `rotate`, `disable`, `enable`, `delete` and `list`;
  - `create` and `rotate` write **only** the password and a newline to stdout, and send everything else to stderr;
  - exit 2 on a refusal.

**Checkpoint**: Automation clients work with service accounts. Person passwords are dead on every path.

---

## Phase 9: User Story 6 - Operator sets up Microsoft sign-in for a new environment (Priority: P3)

**Goal**: One repeatable, secret-free script, `entra-auth-setup.sh`, that runs the prepare and switch stages, plus the diagnostic `lumin8_check_auth` it uses for verification.

**Independent Test**: `bash -n` and `shellcheck` are clean. Against a test resource group, `--stage all` brings the environment to "bootstrap admin can sign in and invite". A second run reports `unchanged` for every step. Running as a user without Owner rights stops at preflight with exit 2. `lumin8_check_auth` prints 6 OK lines.

### Tests for User Story 6

- [X] T070 [P] [US6] Write `plugins/lumin8_auth/tests/test_commands.py`, testing `lumin8_check_auth` with the fake Graph and a patched probe:
  - all OK → exit 0;
  - the probe off → `FAIL` on check 2 and exit 1;
  - the fake missing `User.Invite.All` → check 4 fails;
  - no administrator → check 6 fails;
  - in mode `off`, checks 3–5 still run;
  - the output never contains a token.

### Implementation for User Story 6

- [X] T071 [P] [US6] Create `plugins/lumin8_auth/management/commands/lumin8_check_auth.py`, which prints one `OK`/`FAIL <reason>` line per check:
  1. The config is valid (re-run `conf.load` on `os.environ`).
  2. The probe is on (skipped as `OK (dev)` in dev mode).
  3. A Graph token can be obtained.
  4. `token_roles()` contains `User.Invite.All` and `User.ReadBasic.All`.
  5. A lookup of the bootstrap oid through `GET /users/{oid}` works. Add `GraphClient.get_user(oid)` to `plugins/lumin8_auth/graph.py` and to `FakeGraphClient` in `plugins/lumin8_auth/tests/fakes.py`. When there is no bootstrap oid, print `OK (not set)`.
  6. At least one active administrator exists.

  Exit 0 only when every check is OK.
- [X] T072 [US6] Create `plugins/lumin8_deploy/entra-auth-setup.sh` (`#!/usr/bin/env bash`, `set -euo pipefail`, executable), as in contracts/setup-script.md.
  - **Arguments**: `--resource-group/-g`, `--app`, `--bootstrap-admin`, `--tenant`, `--app-name`, `--public-url`, `--api-paths` (default `/json-rpc/,/xml-rpc/`), `--stage prepare|switch|all`, `--disable` and `--yes`.
  - **Helpers**: `step NAME`, `would_change DESC` (prints, then confirms once unless `--yes`), `unchanged NAME` and `fail STEP MSG` (exit 1).
  - **Preflight**: `az account show`; the Owner check uses `az role assignment list --assignee <me> --include-inherited --scope <rg id>` for `Owner`; the directory role check uses `az rest GET https://graph.microsoft.com/v1.0/me/memberOf/microsoft.graph.directoryRole` for `Global Administrator` or `Privileged Role Administrator`. A missing right exits 2 and names it.
  - **Steps 2–7** follow the contract:
    - `az ad app list --display-name` / `az ad app create --sign-in-audience AzureADMyOrg --web-redirect-uris https://<fqdn>/.auth/login/aad/callback --enable-id-token-issuance true`, then `az ad sp create` if missing. Never `az ad app credential reset`.
    - `az containerapp identity assign --system-assigned`.
    - Graph SP `appRoles` lookup, then `az rest POST …/servicePrincipals/<mi>/appRoleAssignments` for each missing role.
    - `az containerapp auth microsoft update --client-id … --issuer https://login.microsoftonline.com/<tid>/v2.0 --yes` and `az containerapp auth update --enabled true --unauthenticated-client-action RedirectToLoginPage --require-https true --excluded-paths <--api-paths>,/lumin8_auth/signed-out/`.
    - `az ad user show --id <upn>`, falling back to a `mail` filter for guests, then `az containerapp update --set-env-vars LUMIN8_AUTH_MODE=entra LUMIN8_ENTRA_TENANT_ID=… LUMIN8_AUTH_PUBLIC_URL=… LUMIN8_AUTH_API_PATHS=<--api-paths> LUMIN8_BOOTSTRAP_ADMIN_OID=…`.
    - `az containerapp exec … --command "/Kiwi/manage.py lumin8_check_auth"`.
  - **Stages**: `prepare` runs steps 1–4, `switch` runs steps 5–7 (it also runs preflight), and `all` runs everything. `--disable` runs `az containerapp auth update --enabled false` and sets `LUMIN8_AUTH_MODE=off`.
  - **Guarantees**: every write is preceded by a read and a comparison, printing `unchanged` when equal. The script never echoes tokens or secrets, and creates none.
- [X] T073 [P] [US6] Lint the script with `bash -n plugins/lumin8_deploy/entra-auth-setup.sh` and `shellcheck plugins/lumin8_deploy/entra-auth-setup.sh`. Add a `--help` usage text that matches contracts/setup-script.md.

**Checkpoint**: All stories are complete.

---

## Phase 10: Polish & Cross-Cutting Concerns

**Purpose**: Audit coverage, docs, lint, upstream regression, constitution checks.

- [X] T074 [P] Write `plugins/lumin8_auth/tests/test_audit.py`. Drive one flow per event through the services and middleware and assert that every name in `audit.EVENTS` is emitted at least once, with its actor and target (FR-026). Capture all log output (`assertLogs` on the root logger) during sign-in, invite, service-account create and rotate, and an API login, and assert that none of it contains the principal header value, a generated password, a bearer token or a Graph response body.
- [X] T075 [P] Create `plugins/lumin8_auth/README.md`, covering:
  - the modes and env vars (link to the spec contracts);
  - local dev (quickstart §1);
  - Azure setup with prepare → bulk invite → switch;
  - service-account rollout for CI;
  - known limits: a stock `UserField` accepts an inactive username (research R6), a service account can change its own password through the `User.update` RPC (research R7), the "Access" menu item sits under MORE and is visible to all, with non-admins getting 403, the last-administrator rule covers only the overlay's pages: stock admin pages and `User.deactivate` keep upstream's last-superuser guard, so a group-only last administrator can be removed there (recover with `lumin8_grant_admin`), and a stock deactivation clears superuser and staff flags that an overlay restore does not bring back (research R16);
  - removal steps (research R14).
- [X] T076 Run `pylint --load-plugins=kiwi_lint plugins/lumin8_auth` and `npx eslint plugins/lumin8_auth/static/` from the `tcms/` eslint config, and fix the findings.
- [X] T077 Run the full overlay suite with `./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings` and the `lumin8_storage` suite, both green. Run the upstream suite (`make test`) with `LUMIN8_AUTH_MODE` unset to confirm it is unchanged. Run `./manage.py makemigrations --check --dry-run`, which must report no changes.
- [ ] T078 Check the constitution gates (done except the `docker build` step: the registry answered 429 on 2026-12-11, so retry later):
  - `git diff --stat main -- tcms/` is empty;
  - `grep -rn "ROOT_URLCONF" plugins/lumin8_auth` has no hits;
  - no secret-shaped strings appear in `plugins/` (`grep -rniE "client_secret|password\s*=\s*['\"]"`, reviewed by hand);
  - `docker build -f plugins/lumin8_kiwitcms.Dockerfile -t tcms .` succeeds, and in that image `LUMIN8_AUTH_MODE=dev` refuses to start.
- [ ] T079 Validate quickstart.md:
  - run §1 locally in dev mode and §2 tests;
  - on the first Azure environment, run §3 and the §4 story table, including the SC-001, SC-005 and SC-010 timing rows, record the results of the §5 platform facts in `specs/002-o365-entra-login/research.md`, and do a §6 rollback dry run on staging.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)** → **Foundational (Phase 2)** → user stories → **Polish (Phase 10)**.
- T011 (the migration) needs T002 and T010.
- T023–T025 need T006–T022.

### User Story Dependencies

```text
Foundational ─┬─▶ US1 (sign-in) ─▶ US2 (refusals) ─┬─▶ US4 (bootstrap)
              │                                    ├─▶ US5 (dev mode)
              │                                    └─▶ US3 (invite/manage) ─▶ US6 (setup + check)
              └─▶ US7 (API/service accounts)  ── independent of US1–US5 (API path only)
```

- **US1**: needs Foundational only. It is the MVP core.
- **US2**: extends the US1 `resolve_web_user` and `_web` (same files), so it comes after US1. Ship US1 and US2 together, because US2 is a security gate.
- **US3**: needs US1 for the end-to-end claim. Its services, views and pages can be built in parallel with US2 by a second developer, since they touch different functions in `services.py`; merge with care.
- **US4**: extends `resolve_web_user` and needs US2's branch structure.
- **US5**: needs US1's `_web` structure. Its API assertion depends on US7.
- **US6**: `lumin8_check_auth` needs US3's `GraphClient`. The script itself is independent and can start any time.
- **US7**: needs Foundational only (backends, middleware `_api`, models). It can run in parallel with US1–US3. It also touches `access.html`, `access.js` and `services.py`, so coordinate with US3.

### Within Each User Story

- Tests come first and must fail.
- Then services, then middleware or views, then templates and JS, then commands.
- Edits to the same file (`services.py`, `middleware.py`, `views.py`, `urls.py`) are sequential.

### Parallel Opportunities

- Setup: T002–T005.
- Foundational: T008, T009, T012–T016, T018, T019, T022 in parallel, then T023–T025 in parallel.
- US3: tests T037–T039 in parallel; T044, T048, T049, T050 and T051 in parallel once T042 and T043 are done.
- US7: T058–T061 in parallel; T062, T066, T068 and T069 in parallel with backend and service work.
- US6: T072 and T073 (the script) can be done by an operator-focused developer at any point.

---

## Parallel Example: User Story 3

```bash
# Tests first, together:
Task: "Write plugins/lumin8_auth/tests/test_invites.py"
Task: "Write plugins/lumin8_auth/tests/test_access_pages.py"
Task: "Write plugins/lumin8_auth/tests/test_bulk_invite.py"

# After services (T041–T043), UI and CLI together:
Task: "Create plugins/lumin8_auth/forms.py (InviteForm, PersonAccessForm)"
Task: "Create templates access.html, invite.html, person.html, bulk_invite.html"
Task: "Create plugins/lumin8_auth/static/lumin8_auth/js/access.js"
Task: "Create management command lumin8_bulk_invite.py"
Task: "Create management command lumin8_expire_invitations.py"
```

## Parallel Example: User Story 7

```bash
Task: "Write plugins/lumin8_auth/tests/test_api_auth.py"
Task: "Write plugins/lumin8_auth/tests/test_throttle.py"
Task: "Write plugins/lumin8_auth/tests/test_service_accounts.py"
Task: "Write plugins/lumin8_auth/tests/test_tcms_api_contract.py"
Task: "Create plugins/lumin8_auth/throttle.py"
```

---

## Implementation Strategy

### MVP First (US1 + US2)

1. Phase 1 Setup, then Phase 2 Foundational.
2. US1, then US2. **Stop and validate** with a patched probe and seeded invitations: sign-in, refusals, password pages, logout.
3. MVP is not deployable alone, because nobody can invite and there is no bootstrap. The minimum shippable increment is **US1 + US2 + US3 + US4**, plus **US7** if any CI pipeline uses the API.

### Incremental Delivery

1. Foundation → US1 + US2 (invite-only sign-in, fail closed).
2. Add US3: admins invite and manage people, plus bulk migration of existing accounts.
3. Add US4: bootstrap a new environment. **First deployable release.**
4. Add US7 before the switch on any environment with CI pipelines. Rollout: create service accounts and update CI secrets, then switch.
5. Add US5 (developer experience) and US6 (the setup script; until then, set up by hand from contracts/setup-script.md).
6. Polish: audit test, README, lint, constitution checks, quickstart on the real environment.

### Rollout Order on an Environment

`--stage prepare` → `lumin8_service_account create` for each CI pipeline → `lumin8_bulk_invite --list` / `--yes` → `--stage switch` → bootstrap admin signs in → `lumin8_check_auth`.

---

## Notes

- [P] = different files and no dependency on incomplete tasks.
- Never edit `tcms/`. If a task seems to need an upstream change, stop and record it as a known limit instead.
- Never log the principal blob, passwords, tokens or Graph bodies (FR-026).
- Commit after each task or logical group, and stop at each checkpoint to validate.
