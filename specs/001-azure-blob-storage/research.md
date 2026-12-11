# Research: Azure Blob Storage for Uploaded Files

**Feature**: `001-azure-blob-storage` | **Date**: 2026-12-11

Findings from reading the upstream code (`tcms/`), `django-attachments==1.12`, and
`django-storages==1.14.6`. Each item: Decision / Rationale / Alternatives.

## Upstream facts that shape the design

| Fact | Source | Consequence |
|------|--------|-------------|
| Uploads saved via `default_storage` (`STORAGES["default"]`) through `Attachment.attachment_file` (`FileField`, `upload_to="attachments/{app}_{model}/{pk}/{filename}"`) | `attachments/models.py` | Swapping the default storage backend moves all uploads (web, RPC, Markdown editor via `User.add_attachment`) with no upstream change. |
| `FileField.pre_save` writes the file before the DB `INSERT` | Django | Storage failure raises before a row exists → FR-014 holds for free. |
| Max size + script-tag + `.exe` validators run in `AttachmentForm` before save | `attachments/forms.py`, `tcms/kiwi_attachments/validators.py` | FR-013 already satisfied; nothing written to Azure for rejected files. |
| `ViewAttachment` checks `attachments.view_attachment`, then `X-Accel-Redirect` to nginx `/ngx-uploads/` (local disk, `text/plain`) | `tcms/kiwi_auth/views.py`, `etc/nginx.conf` | Cannot serve Azure blobs; overlay needs its own download view. |
| `/uploads/` route only added when `not DEBUG and MEDIA_URL has no host` | `tcms/urls.py` | Overlay must own the route itself (see R2). |
| `attachment_file.url` used in templates and RPC responses (`host_link + url`) | `tcms/rpc/utils.py`, `tcms/rpc/api/user.py` | Storage `url()` must keep returning `MEDIA_URL + name` so no Azure link leaks (FR-009a). |
| `remove_file_from_disk(f)`: `default_storage.exists()` (unguarded) then `delete()` inside `try/except Exception: pass` | `attachments/views.py` | Unguarded `exists()` error aborts delete (good for direct delete, bad for parent cascade); swallowed `delete()` error hides leftovers. See R5. |
| Parent cascade: `pre_delete` → `tcms.signals.handle_attachments_pre_delete` for TestPlan, TestCase, TestRun, TestExecution, Bug | `tcms/*/apps.py`, `tcms/signals.py` | Overlay wraps these receivers (R5). |
| `Attachment.attach_to(update_path=True)` uses `.path` + `os.rename` | `attachments/models.py` | Not called anywhere in `tcms/` (grep). Unsupported on Azure; documented. |
| Settings overrides: every `*.py` in `tcms_settings_dir/` executed alphabetically into product settings globals | `tcms/utils/settings.py`, `tcms/settings/product.py` | Extension point #1 for all wiring. |
| Secrets: `tcms.utils.secrets.get_secret(key, default)` reads env var, or file if value is an absolute path | `tcms/utils/secrets.py` | Reuse for keys / connection strings (Docker secrets parity). |
| `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SecurityMiddleware` on | `tcms/settings/common.py` | `X-Content-Type-Options: nosniff` already on every Django response. |

## R1. Storage backend implementation

- **Decision**: Own `Storage` subclass `lumin8_storage.storage.AzureBlobStorage` built
  directly on `azure-storage-blob` (12.31.x) + `azure-identity` (1.27.x).
- **Rationale**: `django-storages` 1.14.6 declares Django ≤ 5.1; Kiwi runs Django
  6.1.4. We must override nearly every method anyway: `url()` (app URL, never Azure),
  `exists()`/`delete()` (error translation + tolerant mode), download streaming,
  custom endpoint, managed identity, retry/timeouts. Own class is ~200 lines, removes a
  compatibility risk and an indirect dependency.
- **Alternatives**: `django-storages[azure]` subclass (rejected: unsupported Django
  version, override surface ≈ whole class); `django-storages` unmodified (rejected:
  `url()` emits Azure/SAS links, breaks FR-009a).

## R2. Owning `/uploads/` and wrapping attachment delete without touching `tcms/`

- **Decision**: Override `ROOT_URLCONF = "lumin8_storage.urls"` from
  `tcms_settings_dir/` only when Azure storage is active. Overlay urlconf lists
  `^uploads/(?P<path>.+)$` and `^attachments/delete/(?P<attachment_pk>\d+)/$` first,
  then `re_path("", include("tcms.urls"))`, and re-exports
  `handler500 = "tcms.core.views.server_error"`.
- **Rationale**: Settings override is the top-preference extension point
  (Constitution II). First match wins, so upstream `ViewAttachment` and DEBUG
  `static()` routes are shadowed; namespaced `reverse()` still resolves via the include.
- **Alternatives**: `kiwitcms.plugins` entry point named `uploads` (works because
  plugin URLs are appended before the media route, but needs packaging metadata and
  cannot shadow `attachments/delete/`); editing `tcms/urls.py` (violates Principle I).

## R3. Download delivery (FR-007, FR-009, FR-009a, FR-009b)

- **Decision**: `ServeUpload` view, `permission_required("attachments.view_attachment",
  raise_exception=True)`, returns `StreamingHttpResponse` over
  `BlobClient.download_blob().chunks()` with `max_single_get_size = max_chunk_get_size = 512 KiB`.
  Headers: inline image types (`.png .jpg .jpeg .gif .webp` → matching `image/*`),
  everything else `text/plain; charset=utf-8`; `Content-Disposition: inline;
  filename*=UTF-8''<name>`; `Content-Security-Policy: default-src 'none'; sandbox`;
  `Cache-Control: private, no-cache`; `ETag`/`Last-Modified` from blob, `304` on
  `If-None-Match`; `Content-Length` from blob size. Missing blob → `404`.
- **Rationale**: Mirrors today's nginx behaviour (inert `text/plain`) while allowing
  safe raster images inline. Type decided by stored extension, never by blob metadata
  or sniffing; a fake `.png` holding HTML fails to decode as an image and never runs.
  512 KiB GETs bound memory per request (SC-004a): the SDK briefly reserves 8 bytes per
  downloaded byte while assembling each GET, so 1 MiB GETs measured 11.2 MiB peak.
- **Alternatives**: SAS redirect (rejected by clarification Q1); `storage.open()` +
  `FileResponse` (rejected: spools whole blob to temp file first, adds latency).

## R4. Authentication (FR-005)

- **Decision**: `KIWI_AZURE_STORAGE_AUTH=account_key` (default) uses
  account name + key or a connection string; `=managed_identity` uses
  `azure.identity.ManagedIdentityCredential(client_id=<optional>)`, or
  `WorkloadIdentityCredential` when `AZURE_FEDERATED_TOKEN_FILE` is present (AKS
  workload identity).
- **Rationale**: Matches clarification Q2 exactly. `DefaultAzureCredential` rejected
  because it silently accepts env-var service principals and CLI logins (out of scope,
  harder to audit).
- **Alternatives**: SAS token, service principal (out of scope per spec).

## R5. Deletion semantics while Azure is unreachable (FR-012a/b)

- **Decision**: Storage translates `azure.core.exceptions.ServiceRequestError`,
  `ServiceResponseError`, `ClientAuthenticationError`, and 401/403/5xx `HttpResponseError`
  (403 = missing Blob Data role or storage firewall; the SDK raises it as a plain
  `HttpResponseError`)
  into `lumin8_storage.exceptions.StorageUnavailable`. A `contextvars.ContextVar`
  (`delete_mode`) selects behaviour:
  - **strict** (default): `exists()`/`delete()` raise `StorageUnavailable`. Overlay
    wraps the `attachments/delete/` view in `transaction.atomic()`; if `delete()`
    failed (recorded in the context var even though upstream swallows it) the
    transaction is rolled back and the user gets an error message → record and file
    unchanged.
  - **tolerant**: set by overlay replacements of the parent `pre_delete` receivers
    (`AppConfig.ready()` disconnects `tcms.signals.handle_attachments_pre_delete` for
    each sender and connects a wrapper that sets tolerant mode, then calls the
    upstream function). On error `exists()` returns `False`, and the blob path is
    logged at `ERROR` (`lumin8_storage.leftover`) for operator cleanup.
- **Rationale**: Implements clarification Q5 while reusing upstream functions
  (wrapper calls them, no re-implementation, no monkey-patching; signal
  connect/disconnect is Django's public API).
- **Residual risk**: RPC `Attachment.remove_attachment` calls the upstream view
  function directly (not via URL). If `exists()` succeeds and `delete()` then fails,
  the row is deleted and the blob is left; it is logged as leftover. Accepted: narrow
  race, logged, no data exposure (container private).

## R6. Configuration, startup, misconfiguration (FR-004, FR-016, FR-016a/b)

- **Decision**: Pure function `lumin8_storage.conf.apply(scope, environ)` reads
  `KIWI_FILE_STORAGE` + `KIWI_AZURE_STORAGE_*` (see contracts/configuration.md),
  validates, mutates settings scope. Called from `plugins/tcms_settings_dir/lumin8_azure_storage.py`.
  Missing/malformed values raise `ImproperlyConfigured` naming the variable (never its
  value) → process refuses to start (works under uWSGI too, unlike system checks).
  `AppConfig.ready()` runs a 5 s connectivity probe (container properties) in every
  process where Azure is active and `KIWI_AZURE_STORAGE_STARTUP_PROBE` is true
  (no per-command detection; cost ≤ 5 s, never raises on outage). Outage → log
  `ERROR`, startup continues. Probe succeeds but container has public access →
  raise `ImproperlyConfigured("KIWI_AZURE_STORAGE_CONTAINER <name> allows public access; make it private")`
  (deterministic config error, FR-008).
- **Rationale**: Fail fast on config errors, tolerate outages (clarification Q1).
- **Alternatives**: Django system checks only (rejected: not run by WSGI servers).

## R7. Custom endpoints (FR-004, FR-004a)

- **Decision**: Optional `KIWI_AZURE_STORAGE_ENDPOINT` (full blob service URL, e.g.
  `http://azurite:10000/devstoreaccount1`, `https://acct.blob.core.usgovcloudapi.net`,
  private endpoint FQDN). Default `https://<account>.blob.core.windows.net`. Plain
  `http://` rejected unless host is loopback or `KIWI_AZURE_STORAGE_ALLOW_HTTP=true`
  (Azurite in a Docker network). Optional `KIWI_AZURE_STORAGE_AUDIENCE` for managed
  identity token scope in sovereign clouds.
- **Rationale**: One setting covers emulator, private link, and sovereign clouds.

## R8. Migration of existing files (FR-015, SC-005)

- **Decision**: `manage.py migrate_uploads_to_azure [--source DIR] [--dry-run]`.
  Iterates `Attachment` rows (DB is the source of truth), reads
  `<source>/<attachment_file.name>`, uploads to the same blob name. When the source
  file is missing but the blob exists (uploaded after the switch, or local copy
  removed), count as skipped (`azure-only`); missing in both → failed. Skip when blob
  exists with equal size and equal MD5 (`content_settings.content_md5`, which the
  storage computes locally and sets on every upload, app or migration, because Azure
  only fills it automatically for single-shot uploads); otherwise upload with `overwrite=True`. Prints copied/skipped/failed counts
  and failed paths; exit code 1 if any failed. Never modifies source files. Works
  whether or not Azure is the active default storage (overlay app loads when Azure
  settings exist).
- **Rationale**: Idempotent, resumable, verifiable; DB-driven gives exactly "every
  attachment" for SC-005 and reports source files missing on disk.
- **Alternatives**: walk `MEDIA_ROOT` (copies orphans, misses DB/disk mismatches);
  `azcopy` (external tool, no attachment-level report).

## R8a. Web server and worker limits (FR-009b)

- **Facts**: stock `etc/nginx.conf` sets `client_max_body_size 10m`; stock
  `etc/uwsgi.conf` sets `harakiri = 30`, `processes = %k`. nginx buffers uWSGI
  responses (`uwsgi_buffering` default on, temp files up to 1 GiB), so a worker is
  released as soon as Azure→app transfer ends, not when the client finishes.
- **Decision**: No change to upstream config. 100 MB is guaranteed for downloads of
  stored files (e.g. migrated, or uploaded under raised limits). Raising upload size
  above ~7 MB (10 MB body incl. base64 for RPC) requires the operator to mount
  overrides for `client_max_body_size` and, for slow links, `harakiri`; documented in
  the operator README with a compose example. Performance verification (SC-004) runs
  through nginx in the built image, not only the Django test client.
- **Trade-off**: each download now holds a uWSGI worker while bytes come from Azure
  (previously nginx served disk directly). Acceptable at expected sizes; documented
  for capacity planning.

## R9. Resilience parameters

- **Decision**: Azure SDK `ExponentialRetry(retry_total=2, initial_backoff=1, increment_base=2)` (waits ~1 s then ~3 s; the SDK default waits 15 s then 18 s), connection timeout 5 s, read timeout 20 s
  (overridable). Upload `max_concurrency=2`, single-shot for ≤ 4 MiB.
- **Rationale**: Outage errors reach users in seconds, not minutes; defaults fine for
  ≤ 100 MB files.

## R10. Testing

- **Decision**: Unit tests with a mocked `ContainerClient` (config parsing, content
  types, headers, permissions, delete modes, middleware, migration report). Integration
  tests against Azurite (`mcr.microsoft.com/azure-storage/azurite`), enabled when
  `LUMIN8_AZURITE_URL` is set, otherwise skipped. Settings module
  `plugins/lumin8_storage/tests/settings.py` extends `tcms.settings.test`.
  Run: `./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings`.
  Upstream `make test` runs unchanged (Azure off by default).
- **Memory check (SC-004a)**: integration test streams a 100 MB blob and asserts
  `tracemalloc` peak growth < 10 MB.

## R11. Packaging and deployment

- **Decision**: All overlays live in `plugins/` as one pip package (`plugins/pyproject.toml`,
  `lumin8-plugins`) that pins `azure-storage-blob==12.31.1` and `azure-identity==1.27.1`.
  Downstream image `plugins/lumin8_kiwitcms.Dockerfile` (`FROM pub.kiwitcms.eu/kiwitcms/kiwitcms`)
  runs `pip install plugins/` (tests excluded) and copies `plugins/tcms_settings_dir/lumin8_*.py` into the stock `tcms_settings_dir`
  into the venv. No change
  to upstream `Dockerfile`, `requirements/base.txt`, or nginx config.
- **Rationale**: Constitution technical constraints: Docker changes limited to
  installing the overlay.
