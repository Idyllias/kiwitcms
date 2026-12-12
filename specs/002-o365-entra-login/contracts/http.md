# Contract: HTTP Behaviour

Covers `entra` mode unless noted. In `dev` mode the same rules apply, except that the
identity comes from `LUMIN8_DEV_USER_*`, there is no probe, and logout ends at
`/lumin8_auth/signed-out/` directly (there is no `/.auth/` locally). In `off` mode nothing here
applies, and the `/lumin8_auth/` pages return 404.

## Path classes (decided by `IdentityMiddleware`)

| Class | Paths | Identity source | X-MS-* headers |
|-------|-------|-----------------|----------------|
| API | prefixes in `LUMIN8_AUTH_API_PATHS` (`/json-rpc/`, `/xml-rpc/`) | Django session only: from `Auth.login` (service accounts) or an existing web session (FR-025f) | **ignored** |
| Public | `/lumin8_auth/signed-out/` | none (anonymous) | ignored |
| Web | everything else | the platform principal (research R1, R5), only while the probe says "on" | trusted when the probe is on |

## Web paths

| Situation | Response |
|-----------|----------|
| Probe not "on" | `503` "Sign-in is not available" page. Nobody is signed in. Logged as `identity_untrusted` (FR-002, FR-023). |
| Principal missing, malformed, wrong IdP, or `-ID` ≠ the oid claim | `403` no-access page. Logged as `signin_refused reason=bad_principal`. |
| Tenant ≠ `LUMIN8_ENTRA_TENANT_ID` | `403` no-access page. `reason=foreign_tenant`. |
| Linked and active | The request proceeds as that user. Name and email are refreshed (FR-004). |
| Linked but inactive (access removed) | Logout, then `403` no-access page. `reason=removed` (FR-009, SC-004). |
| Not linked, but a claimable invitation exists (research R5 step 4) | The invitation is claimed and the user is created or linked. The request proceeds. Logged as `invite_accepted` and `signin`. |
| Not linked, oid = bootstrap | Superuser created or linked. The request proceeds. Logged as `bootstrap_admin_linked`. |
| Anything else | `403` no-access page. No user is created (FR-008). `reason=not_invited` |

**No-access page** (`lumin8_auth/no_access.html`, status 403):
- shows "You are signed in as <name> (<email>)";
- says "You don't have access to Kiwi TCMS. Ask an administrator to invite you.";
- has a sign-out button;
- shows no Kiwi navigation and no data.

## Stock password pages (FR-005)

| Path | Method | Response |
|------|--------|----------|
| `/accounts/login/` | any | `302` → `next` if it is a safe relative path, otherwise `/` (Easy Auth handles sign-in). |
| `/accounts/register/`, `/accounts/passwordreset/…`, `/admin/login/`, `/admin/password_change/…` | any | `302` → `/`. The registration URL is also not mounted (`REGISTRATION_ENABLED=False`). |
| `/accounts/logout/` | POST | Stock `LogoutView` (stock CSRF check, `logout()`). The middleware rewrites its redirect to `302` → `/.auth/logout?post_logout_redirect_uri=/lumin8_auth/signed-out/` (FR-006); in dev mode → `/lumin8_auth/signed-out/`. GET gets the stock `405`. |
| `/lumin8_auth/signed-out/` | GET | `200` "You are signed out" page with a "Sign in again" link → `/`. |

## API paths (FR-025, 025b–f)

The endpoints, wire format and methods are unchanged from upstream.

`Auth.login(username, password)` succeeds only if all of these hold, checked in this
order (research R7, R8):

1. the source address is not blocked;
2. the account is a service account;
3. it is active;
4. its password has not expired;
5. it has no administrator rights;
6. the password matches.

Any failure gives the upstream RPC error `"Wrong username or password"`, with the same
code as stock, so no account information is leaked. The real reason is logged as
`api_login_refused reason=<…>`. A blocked address is logged as `reason=blocked`, and
10 failures within 15 min from one address are logged as `api_address_blocked`.

Other API calls: the session user is checked on every request.
- Inactive (removed or disabled) → anonymous, and the upstream permission errors apply.
- A session whose backend is no longer configured (created by stock `ModelBackend` before
  the switch) → anonymous.
- A person's web session while the probe is not "on" → session ended (the same rule as
  web paths, FR-002).
- A service account with an expired password or administrator rights → session ended.
- Otherwise the request proceeds, and service-account `last_used_at` is updated (at most
  once every 5 min).

The browser UI's own RPC calls carry the web session cookie, so they keep working
(FR-025f).

## Access-management pages (`/lumin8_auth/…`, administrators only; others get 403, FR-018)

| Path | Method | Purpose |
|------|--------|---------|
| `access/` | GET | Tabs: People (every account that is not a service account, linked or not: status (active, removed, or "not linked" for older accounts that still need an invitation), groups, last sign-in, invited by and when, last change; FR-026a), Invitations (pending / accepted / cancelled / expired, with resend and cancel), Service accounts (status, groups, last use, created by and when, rotated at, expires at, ⚠ when expiring within 14 days or flagged admin). |
| `access/invite/` | GET, POST | Invite form: email (typeahead), display name, groups (multi-select, default `DEFAULT_GROUPS`), optional existing account to link. POST → the invitation is created, or the form is shown again with the directory's reason (FR-019) or a retry message. |
| `access/directory-search/?q=` | GET (JSON) | `q` of 3 or more characters gives `{"results":[{"id","name","email","guest":bool,"state":"linked|invited|none"}], "available":true}`, at most 10 results. If the directory is down: `{"results":[],"available":false}`. Fewer than 3 characters: `400`. |
| `access/invitations/<id>/resend/` | POST | Graph invite again, `sent_at`/`expires_at` reset. |
| `access/invitations/<id>/cancel/` | POST | Status set to cancelled. |
| `access/people/<user_id>/` | GET, POST | Change groups, remove or restore access. Last-administrator guard (FR-011): if the action would leave no administrator, it is refused with the message "At least one active administrator must remain". |
| `access/bulk-invite/` | GET | Lists eligible accounts (email and groups, checkbox ticked), plus not-invitable accounts with their reason. |
| `access/bulk-invite/batch/` | POST (JSON) | Body `{"user_ids":[…≤20], "groups_mode":"keep"}` → `{"sent":[…],"skipped":[{"id","reason"}],"failed":[{"id","reason"}]}`. The page's script sends batches one after another and adds up the summary (research R12). |
| `access/service-accounts/new/` | GET, POST | Name, description, groups (not Administrator), expiry (date, default +1 year, or "no expiry"). POST → a page showing the generated password **once**, with a copy button and the warning "This password will not be shown again" (FR-025a). |
| `access/service-accounts/<id>/` | GET, POST | Disable, enable, change groups, change expiry. |
| `access/service-accounts/<id>/rotate/` | POST | New password with a new expiry (default +1 year), shown once. |
| `access/service-accounts/<id>/delete/` | POST | Deletes the account, or gives the message "Account owns records; disable it instead". |

Each tab and list shows an empty state when it has no rows (for example "No pending
invitations" with an "Invite someone" link), and the typeahead shows "Searching…" while a
request is in flight (`aria-busy="true"` on the listbox) and "No matches — type a full
email address" when it returns nothing.

**Stock pages and the API** (research R16): the overlay does not change them. Upstream
already refuses to deactivate or delete the last superuser there. Removing a group-only
administrator there is not checked; recover with `lumin8_grant_admin`.

All POSTs are CSRF-protected (stock middleware). Every state change emits an audit event
(research R13). The pages extend `base.html` and use stock PatternFly classes only.
