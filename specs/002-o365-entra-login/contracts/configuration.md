# Contract: Deployment Configuration

`lumin8_auth.conf.apply(globals(), os.environ)` reads these settings once, at settings
load. It is called from `plugins/tcms_settings_dir/lumin8_auth.py`. None of the values
is secret (SC-007). Easy Auth needs no client secret (research R3), and Graph uses the
managed identity (research R4).

| Variable | Default | Meaning |
|----------|---------|---------|
| `LUMIN8_AUTH_MODE` | `off` | `off`, `entra` or `dev`. Any other value refuses to start. |
| `LUMIN8_ENTRA_TENANT_ID` | — | Tenant GUID. Required for `entra`. Principals from other tenants are refused. Also used to build the Graph authority. |
| `LUMIN8_AUTH_PUBLIC_URL` | — | Canonical `https://` origin of the site, with no path. Required for `entra`. Used as the probe target (research R2), the invitation redirect URL and in sign-out links. |
| `LUMIN8_BOOTSTRAP_ADMIN_OID` | — | Object-id GUID of the first administrator (FR-020). Optional. If it is empty and no administrator exists, the app logs a warning at startup (Story 4 #3). |
| `LUMIN8_BOOTSTRAP_ADMIN_USERNAME` | — | Optional existing Kiwi username to link to the bootstrap admin instead of creating an account (Story 4 #1). |
| `LUMIN8_AUTH_TRUSTED_PROXY_HOPS` | `1` | How many right-most `X-Forwarded-For` entries come from trusted proxies (research R8). `0` means use `REMOTE_ADDR`. |
| `LUMIN8_AUTH_API_PATHS` | `/json-rpc/,/xml-rpc/` | Path prefixes treated as API (research R7). They must match the Easy Auth excluded paths; the setup script sets both from its one `--api-paths` value. |
| `LUMIN8_GRAPH_MANAGED_IDENTITY_CLIENT_ID` | — | A user-assigned identity client ID. Leave it out for the system-assigned identity. |
| `LUMIN8_DEV_USER_EMAIL` | — | Required for `dev`. The fake user's email and username. |
| `LUMIN8_DEV_USER_GROUPS` | `Tester` | Comma-separated existing group names for the fake user. `superuser` is also allowed and makes the user a superuser. |
| `LUMIN8_PRODUCTION_BUILD` | unset | Set to `1` by `plugins/lumin8_kiwitcms.Dockerfile`. Not meant to be set by operators. |
| `LUMIN8_GRAPH_CLIENT` | `lumin8_auth.graph.GraphClient` | Dotted path, so tests and dev can plug in a fake. |

## Activation rules

| `LUMIN8_AUTH_MODE` | Effect on settings |
|--------------------|--------------------|
| `off` / unset | No change to authentication. The app stays installed through its entry point, so its models and commands exist (including bulk invite before the switch, FR-016b). The menu item and pages are hidden: pages return 404. |
| `entra` | `REGISTRATION_ENABLED=False`. In `AUTHENTICATION_BACKENDS`, `ModelBackend` is replaced by `lumin8_auth.backends.EntraBackend` and `lumin8_auth.backends.ServiceAccountBackend`; the guardian backend is kept. `lumin8_auth.middleware.IdentityMiddleware` is inserted right after `django.contrib.auth.middleware.AuthenticationMiddleware`. |
| `dev` | The same as `entra`, except that the middleware signs in the fake user instead of reading the principal. There is no probe. |

## Refusal to start (`ImproperlyConfigured`; names the variable, never echoes a value)

- `LUMIN8_AUTH_MODE must be one of off, entra, dev`.
- `LUMIN8_AUTH_MODE=dev is not allowed in a production build`. Raised when
  `LUMIN8_PRODUCTION_BUILD=1` or `DEBUG` is false (FR-022).
- `LUMIN8_ENTRA_TENANT_ID is required when LUMIN8_AUTH_MODE=entra` (the same form applies
  to `LUMIN8_AUTH_PUBLIC_URL`).
- `LUMIN8_AUTH_PUBLIC_URL must be an https:// origin without a path`.
- `LUMIN8_ENTRA_TENANT_ID must be a GUID` (the same form applies to
  `LUMIN8_BOOTSTRAP_ADMIN_OID`).
- `LUMIN8_DEV_USER_EMAIL is required when LUMIN8_AUTH_MODE=dev`.
- `LUMIN8_AUTH_TRUSTED_PROXY_HOPS must be an integer 0-5`.
- `LUMIN8_AUTH_API_PATHS entries must start and end with / and must not be /, empty, or
  under /accounts/, /admin/ or /lumin8_auth/`. Every path the platform leaves unprotected
  must be one the app treats as API or public, because the app trusts identity headers
  only on protected (web) paths (research R1).

## Errors on first use (checked against the DB, which settings cannot reach)

- Dev mode, first web request: `LUMIN8_DEV_USER_GROUPS names a group that does not exist: <name>`
  (`ImproperlyConfigured`, so the request fails with 500 and the log names the group;
  group names are not secret). Fix the variable and restart.

## Runtime warnings (logged, app keeps running)

- `entra` mode with no active administrator and an empty `LUMIN8_BOOTSTRAP_ADMIN_OID`:
  `WARNING lumin8_auth: no administrator can sign in; set LUMIN8_BOOTSTRAP_ADMIN_OID`
  (Story 4 #3).
- Probe not "on": `ERROR lumin8_auth: platform sign-in not detected at <PUBLIC_URL>/.auth/login/aad (<status>); admitting nobody`
  (FR-023). This is logged at most once per 30 s per process.

## Easy Auth configuration (set by the setup script; must agree with the above)

| Easy Auth setting | Value |
|-------------------|-------|
| Platform enabled | `true` |
| Provider | Microsoft, client ID = app registration, issuer `https://login.microsoftonline.com/<tenant>/v2.0`, no client secret |
| Unauthenticated action | `RedirectToLoginPage` |
| Excluded paths | every `LUMIN8_AUTH_API_PATHS` entry, plus `/lumin8_auth/signed-out/` |
| Require HTTPS | `true` |
| Token store | off (not needed) |
