# Data Model: Azure Blob Storage for Uploaded Files

**Feature**: `001-azure-blob-storage` | **Date**: 2026-12-11

No database schema changes. No migrations. Upstream `attachments.Attachment` is reused
as-is (Constitution V: overlay removable without data loss).

## StorageConfig (in-memory, built at settings load)

Built by `lumin8_storage.conf.apply()` from environment (see
`contracts/configuration.md`). Frozen dataclass stored as `settings.LUMIN8_AZURE_STORAGE`.

| Field | Type | Required | Rule |
|-------|------|----------|------|
| `active` | bool | — | `True` iff `KIWI_FILE_STORAGE == "azure"` |
| `auth` | `"account_key"` \| `"managed_identity"` | default `account_key` | other values → `ImproperlyConfigured` |
| `account_name` | str | yes, unless `connection_string` | `^[a-z0-9]{3,24}$` |
| `account_key` | secret str | when `auth=account_key` and no `connection_string` | base64; never logged |
| `connection_string` | secret str | alternative to name+key | must contain `AccountName=` and `AccountKey=`; never logged |
| `managed_identity_client_id` | str \| None | no | GUID when set |
| `container` | str | yes | `^[a-z0-9](?!.*--)[a-z0-9-]{1,61}[a-z0-9]$` |
| `prefix` | str | no, default `""` | no leading `/`, no `..`; normalised to end with `/` |
| `endpoint` | URL \| None | no | `https://` required unless loopback host or `KIWI_AZURE_STORAGE_ALLOW_HTTP=true` |
| `audience` | str \| None | no | token audience for sovereign clouds |
| `connect_timeout` | int seconds | default `5` | positive int |
| `read_timeout` | int seconds | default `20` | positive int |
| `startup_probe` | bool | default `True` | tests set `False` |

`repr()` masks `account_key` and `connection_string` (`"***"`), satisfying FR-006.

**State**: config present + `active=False` → overlay app loaded (commands available,
e.g. migration before switch) but `STORAGES["default"]`, `ROOT_URLCONF`, middleware
untouched. Config absent → overlay contributes nothing (FR-002).

## Stored file (Azure blob)

| Attribute | Source | Notes |
|-----------|--------|-------|
| blob name | `prefix + Attachment.attachment_file.name` | name identical to local relative path (`attachments/<app>_<model>/<pk>/<filename>`), so migration is path-preserving |
| unique name | Django `Storage.get_available_name()` | appends `_<7 random chars>` before extension when name exists (FR-011) |
| content | upload bytes | |
| `content_settings.content_type` | `application/octet-stream` always | serving type decided by the app, not Azure |
| `content_settings.content_md5` | computed locally on every write | migration integrity check |
| size, etag, last_modified | Azure | used for `Content-Length`, `ETag`, `Last-Modified`, migration skip |

Relationship: 1 `Attachment` row ↔ 1 blob (by name). Display name = basename of the
stored name (upstream `Attachment.filename`), unchanged.

### Lifecycle

```text
(upload validated) ──save──▶ STORED ──GET /uploads/…──▶ STORED (streamed)
       │ storage error                │ delete (strict, Azure ok)  → DELETED (blob + row)
       ▼                              │ delete (strict, Azure down)→ STORED (row kept, error shown)
  no row, error shown                 │ parent delete (tolerant, Azure down) → LEFTOVER (row gone, blob logged)
                                      ▼
                                   DELETED
```

## Delete mode (request-scoped context variable)

| Value | Set by | `exists()` on outage | `delete()` on outage |
|-------|--------|----------------------|----------------------|
| `strict` (default) | — | raises `StorageUnavailable` | if a strict tracker is active (overlay delete view): record failure, raise, view rolls back, **no leftover log**; if no tracker (RPC path, upstream swallows): log leftover, raise |
| `tolerant` | overlay parent `pre_delete` wrapper | logs leftover, returns `False` | logs leftover, returns |

## StorageUnavailable (exception)

`lumin8_storage.exceptions.StorageUnavailable(Exception)`. Message is user-safe and
secret-free: "File storage is temporarily unavailable. Please try again later."
Original Azure exception chained (`raise … from err`) and logged server-side only.

## MigrationReport

| Field | Type |
|-------|------|
| `copied` | int |
| `skipped` | int (blob present with same size + MD5, or source missing but blob present = `azure-only`) |
| `failed` | list of (`attachment_id`, `name`, reason) — reasons: `missing-source`, `upload-error`, `verify-mismatch` |
| `dry_run` | bool |

Exit code `0` when `failed` empty, else `1`.
