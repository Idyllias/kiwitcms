# Data Model: Microsoft 365 (Entra ID) Sign-In

**Feature**: `002-o365-entra-login` | **Plan**: [plan.md](plan.md)

All new models live in `plugins/lumin8_auth/models.py` and have their own migrations
(Principle V). Upstream models get no schema change. Upstream `auth.User` and
`auth.Group` are only referenced by foreign key and used through ordinary data writes.

## Upstream entities used (no schema change)

| Entity | Use in this feature |
|--------|---------------------|
| `auth.User` | A person's account or a service account. `is_active` is the access state: `False` = removed or disabled (research R6). `first_name`, `last_name` and `email` are refreshed from the directory on sign-in (FR-004). Linked people and service accounts are distinguished by the overlay rows below. A linked person's password is set unusable. |
| `auth.Group` | The groups granted by an invitation or to a service account (FR-012, FR-025a). `Administrator` is the admin group (FR-018). |

**Administrator** (derived, not stored): `is_active and (is_superuser or groups contains
"Administrator")`, excluding service accounts.

## New entities

### DirectoryLink (FR-003, spec "Directory identity link")

| Field | Type | Rules |
|-------|------|-------|
| `user` | OneToOne → `auth.User`, `on_delete=CASCADE` | Unique: one directory identity per account. |
| `tenant_id` | UUID | Must equal `LUMIN8_ENTRA_TENANT_ID` at creation. |
| `object_id` | UUID | Unique together with `tenant_id`. The permanent Entra object id (oid). |
| `linked_at` | datetime | Set once. |
| `last_seen_at` | datetime, nullable | Updated on sign-in, at most once every 5 min (FR-026a "last sign-in"). |

Rules:
- A link can never be created for a user who has a `ServiceAccount` (FR-025b).
- Matching uses only (`tenant_id`, `object_id`), never email (FR-003).

### Invitation (FR-012–FR-019)

| Field | Type | Rules |
|-------|------|-------|
| `email` | email, ≤254 | Stored lowercased. Compared case-insensitively. |
| `display_name` | str, ≤256, blank | From the directory suggestion, or typed. |
| `groups` | M2M → `auth.Group` | At least one. Default: `settings.DEFAULT_GROUPS` (Tester). |
| `existing_user` | FK → `auth.User`, nullable, `SET_NULL` | Account to take over on claim (FR-016). Must be active, not a service account and not already linked. |
| `kind` | enum `member` / `guest` | `member`: resolved from the directory without an email. `guest`: a Graph invitation was sent (FR-013). |
| `tenant_id`, `object_id` | UUID, **required** | Resolved directory identity, always set at send time: from the directory lookup (member or existing guest) or from the Graph invitation response's `invitedUser.id` (research R4). The only claim key (FR-014). |
| `status` | enum `pending` / `accepted` / `cancelled` / `expired` | See transitions. |
| `invited_by` | FK → `auth.User`, nullable, `SET_NULL` | Null when sent from the command line with no `--actor`. |
| `sent_at` | datetime | Set on create and on resend. |
| `expires_at` | datetime | `sent_at + 30 days` (FR-017). Reset on resend. |
| `accepted_at` | datetime, nullable | |
| `accepted_user` | FK → `auth.User`, nullable, `SET_NULL` | The account the invitation was bound to (FR-014). |
| `cancelled_by`, `cancelled_at` | FK nullable, datetime nullable | |

Constraints:
- At most one `pending` invitation per `object_id` (partial unique index where
  `status='pending'`).
- At most one `pending` invitation per lowercased `email` (partial unique index).
- At most one pending or accepted invitation per `existing_user`. This makes bulk invite
  re-runs safe (FR-016a). It is enforced in the service layer, with a partial unique
  index on `existing_user` where the status is in (`pending`, `accepted`).

State transitions:

```text
            send (Graph OK / member resolved)
   (none) ───────────────────────────────▶ pending
                                             │  │  │
          claim at sign-in (tenant + oid     │  │  │ now > expires_at
          match only; never by email)        │  │  └──────────────▶ expired
                     ┌───────────────────────┘  │                      │
                     ▼                          │ cancel               │ resend
                 accepted                       ▼                      ▼
                                            cancelled               pending (new sent_at/expires_at)
pending ── resend ──▶ pending (sent_at, expires_at reset)
```

- If Graph rejects the send or is unavailable, **no row** is created (FR-019).
- `expired` is applied lazily (research R13) and by `lumin8_expire_invitations`.
- `accepted`, `cancelled` and `expired` are terminal, except that `expired` can be resent.
  A new invitation can always be created for the same person.

### AccessRecord (FR-026a, spec "Kiwi TCMS account" additions)

One row per person account managed by this feature. It is created at claim or bootstrap,
or on the first overlay access change to an older account that has none
(`get_or_create`).

| Field | Type | Rules |
|-------|------|-------|
| `user` | OneToOne → `auth.User`, CASCADE | |
| `invited_by` | FK → `auth.User`, nullable, `SET_NULL` | Copied from the invitation. Null for the bootstrap admin. |
| `invited_at` | datetime, nullable | |
| `access_changed_at` | datetime | Last change to `is_active` or to groups. |
| `access_changed_by` | FK → `auth.User`, nullable, `SET_NULL` | |

"Last sign-in" comes from `DirectoryLink.last_seen_at`. Status comes from
`User.is_active`.

### ServiceAccount (FR-025, 025a, 025b, 025d)

| Field | Type | Rules |
|-------|------|-------|
| `user` | OneToOne → `auth.User`, CASCADE | Username must be unique among all users (edge case "name clash"). Must never be superuser, staff or in `Administrator`. Never has a `DirectoryLink`. |
| `description` | str, ≤256, blank | For example, which pipeline uses it. |
| `created_by` | FK → `auth.User`, nullable, `SET_NULL` | |
| `created_at` | datetime | |
| `password_rotated_at` | datetime | Set at creation and at every rotation. |
| `password_expires_at` | datetime, nullable | Null means "no expiry". Default: `password_rotated_at + 365 days`. |
| `last_used_at` | datetime, nullable | Updated at API login, and on API requests at most every 5 min. |

Derived:
- `expiring_soon`: `password_expires_at` is within 14 days.
- `expired`: `password_expires_at` is earlier than now.

State: active ↔ disabled through `User.is_active`. Deleting removes the `User`, so the
cascade removes this row. Past records keep the user FK only if upstream rows reference
it: the delete is refused with a message if the account owns upstream records
(`ProtectedError`). The administrator should disable it instead.

Password: generated with `secrets.token_urlsafe(32)`, about 43 characters, stored only
as a Django hash, and returned once (FR-025a).

### ApiLoginFailure (FR-025e)

| Field | Type | Rules |
|-------|------|-------|
| `address` | GenericIPAddress | Indexed with `at`. |
| `username` | str, ≤150 | As submitted. Used only for logs and diagnosis. |
| `at` | datetime | Rows older than 15 min are deleted on each insert. |

### ApiLoginBlock (FR-025e)

| Field | Type | Rules |
|-------|------|-------|
| `address` | GenericIPAddress | Unique. |
| `blocked_until` | datetime | Set to now + 15 min when 10 or more failures fall within 15 min. Expired rows are ignored and deleted lazily. |

### Access event (not stored)

These events are written only to the `lumin8_auth.audit` log (FR-026, FR-026b). The
event names are in [research.md R13](research.md).

## Validation rules (cross-entity)

- **Last administrator** (FR-011): any overlay action that would leave zero
  administrators is refused. That covers removing access, changing groups, removing your
  own rights and unlinking. The overlay services check inside the transaction
  (`select_for_update` on candidate users). On stock admin pages and the API, upstream
  already protects the last superuser; group-only administrators there are a known limit
  (research R16). Commands that restore an administrator are never blocked.
- **Service account groups** (FR-025b): `Administrator` is rejected in the overlay forms.
  If the group is added another way (stock admin pages), `ServiceAccountBackend` refuses
  the login and the access page flags the account.
- **Invitation link target** (FR-016): `existing_user` must be active, unlinked and not a
  service account, and must have no other pending or accepted invitation. The system
  never links automatically by email.
- **Email**: a valid email address (Django `EmailValidator`). For bulk invite, accounts
  with an empty or invalid email are listed as "not invitable".
