# Implementation Plan: Azure Blob Storage for Uploaded Files

**Branch**: `001-azure-blob-storage` | **Date**: 2026-12-11 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/001-azure-blob-storage/spec.md`

## Summary

Let operators store Kiwi TCMS uploads (attachments, Markdown editor images, RPC
uploads) in a private Azure Blob Storage container instead of local disk, chosen by
environment variables. Delivered as a removable overlay Django app `lumin8_storage`
wired in through `tcms_settings_dir/`, with zero edits under `tcms/`. The overlay
provides: an own `Storage` backend on `azure-storage-blob` (account key or managed
identity, custom endpoint), an overlay urlconf that owns `/uploads/` (permission
check + chunked streaming, inert content types, safe images inline) and wraps
attachment delete (strict, transactional), tolerant parent-delete signal wrappers,
an outage middleware, a startup probe, plus `check_azure_storage` and
`migrate_uploads_to_azure` commands. Details: [research.md](research.md).

## Technical Context

**Language/Version**: Python 3.14 (Docker image), 3.13+ locally; Django 6.1.4
**Primary Dependencies**: `azure-storage-blob==12.31.1`, `azure-identity==1.27.1`
(new, overlay-only, pinned in `plugins/pyproject.toml`); upstream `django-attachments==1.12`
**Storage**: Azure Blob Storage (private container) for uploaded files; DB unchanged
(no migrations)
**Testing**: Django test runner (`./manage.py test lumin8_storage`), `unittest.mock`
for unit tests, Azurite emulator for integration tests (skipped when not available)
**Target Platform**: Linux container (`pub.kiwitcms.eu/kiwitcms/kiwitcms` base) on
Azure (App Service / AKS / VM) or anywhere with network access to Azure
**Project Type**: Web application (Django monolith) + overlay Django app
**Performance Goals**: 5 MB upload/download < 5 s (SC-004); 100 MB download with
< 10 MB per-request memory growth, 10 concurrent OK (SC-004a)
**Constraints**: no edits under `tcms/`; no Azure URL ever exposed; secrets never
logged; outage errors surface within ~seconds (SDK retries 2, connect 5 s, read 20 s);
stock nginx `client_max_body_size 10m` and uWSGI `harakiri=30` are left unchanged
(larger uploads need operator-mounted overrides, see research R8a)
**Scale/Scope**: single container per deployment; file sizes ≤ 100 MB; existing
installs up to tens of thousands of attachments for migration

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- [x] **New code lives in overlay app (not under `tcms/`)**. Overlay files added:
  `plugins/lumin8_storage/` (app, see Project Structure), `plugins/tcms_settings_dir/lumin8_azure_storage.py`,
  `plugins/pyproject.toml`, `plugins/lumin8_kiwitcms.Dockerfile`. This feature adds no UI
  screens; the overlay holds storage plumbing only, so it is a separate app from the
  future `lumin8_ui`. Each can be removed on its own.
- [x] **`tcms/` files touched: zero.** Upstream `ViewAttachment`, `tcms/urls.py`,
  `tcms/signals.py`, `etc/nginx.conf`, `requirements/base.txt` and `Dockerfile` are all
  left as they are.
- [x] **Extension points (Principle II)**: (1) settings override in
  `plugins/tcms_settings_dir/lumin8_azure_storage.py` sets `STORAGES`, `INSTALLED_APPS`, `MIDDLEWARE`,
  `ROOT_URLCONF`; (4) overlay URL routes and views that call upstream code: the
  delete wrapper calls `attachments.views.delete_attachment`, and the signal wrappers
  call `tcms.signals.handle_attachments_pre_delete` through Django's public
  `Signal.disconnect`/`connect`. Nothing is monkey-patched.
- [x] **Theme tokens / overlay removable**: no styling is involved. Removing the
  settings file or setting `KIWI_FILE_STORAGE=local` restores stock behaviour exactly.
- [x] **UX acceptance criteria defined**: the spec covers user stories US1–US4,
  SC-001–SC-007, friendly error states (upload, delete, download 503) and inline
  images.
- [x] **Overlay tests added; upstream tests unchanged**: tests live in
  `plugins/lumin8_storage/tests/`, and `make test` runs unmodified with Azure off.
- [x] **Reversibility (Principle V)**: no overlay models and no migrations. Rolling
  back is a config change; files uploaded while Azure was active stay in Azure
  (documented).

**Gate result: PASS. No violations.**

**Post-design re-check (after Phase 1): PASS.** The contracts and data model add no
upstream edits, models or migrations. ROOT_URLCONF is only overridden when Azure is
active, and the overlay urlconf re-exports upstream `handler500` and includes
`tcms.urls` unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/001-azure-blob-storage/
├── plan.md              # this file
├── research.md          # Phase 0: decisions R1–R11
├── data-model.md        # Phase 1: config, blob, delete modes, migration report
├── quickstart.md        # Phase 1: Azurite dev loop, verification, deploy, rollback
├── contracts/
│   ├── configuration.md       # env vars, activation rules, error messages
│   ├── http.md                # /uploads/, /attachments/delete/, upload failures
│   └── management-commands.md # check_azure_storage, migrate_uploads_to_azure
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks, not created here)
```

### Source Code (repository root)

```text
plugins/lumin8_storage/                      # overlay Django app (new)
├── __init__.py
├── apps.py                          # AppConfig.ready(): signal wrappers, startup probe
├── conf.py                          # StorageConfig + apply(scope, environ) (pure, no Django imports at module load)
├── exceptions.py                    # StorageUnavailable
├── storage.py                       # AzureBlobStorage(Storage): client factory, _save/_open/exists/delete/size/url/get_modified_time, open_stream()
├── delete_mode.py                   # ContextVar strict/tolerant + helpers, leftover logger
├── signals.py                       # tolerant wrapper around tcms.signals.handle_attachments_pre_delete
├── content_types.py                 # extension → (content-type, inline?) policy
├── views.py                         # ServeUpload, delete_attachment_strict
├── urls.py                          # /uploads/, /attachments/delete/, include("tcms.urls"), handler500
├── middleware.py                    # StorageUnavailableMiddleware.process_exception
├── settings_devel.py                # tcms.settings.devel + conf.apply (local dev)
├── management/commands/
│   ├── check_azure_storage.py
│   └── migrate_uploads_to_azure.py
└── tests/
    ├── settings.py                  # tcms.settings.test + conf.apply, probe off
    ├── fakes.py                     # in-memory fake ContainerClient
    ├── test_conf.py                 # FR-002/004/005/006/016a/018 validation matrix
    ├── test_client.py               # error translation, credential/endpoint selection
    ├── test_storage.py              # save/unique names/url/exists/delete
    ├── test_uploads.py              # UI/RPC/editor upload, size limit, delete
    ├── test_urls.py                 # overlay urlconf resolves upstream routes
    ├── test_views.py                # permissions, headers, types, 304/404/503, path rules
    ├── test_no_azure_urls.py        # no Azure host/SAS in pages or RPC output
    ├── test_migrate.py              # migration report/idempotency/azure-only/dry-run
    ├── test_check_command.py        # check_azure_storage steps and exit codes
    ├── test_middleware.py           # upload failure: JSON/redirect/RPC, no row created
    ├── test_delete.py               # strict rollback, tolerant cascade, RPC leftover
    ├── test_startup.py              # fail-fast config, outage probe, public refusal
    └── test_azurite.py              # end-to-end against Azurite (skipped w/o LUMIN8_AZURITE_URL), 100 MB memory

plugins/tcms_settings_dir/lumin8_azure_storage.py   # 3 lines: from lumin8_storage import conf; conf.apply(globals(), os.environ)
plugins/pyproject.toml               # lumin8-plugins package: every lumin8_* app + pinned azure-storage-blob, azure-identity
plugins/lumin8_kiwitcms.Dockerfile            # FROM kiwitcms image; pip install plugins/; copy plugins/tcms_settings_dir/lumin8_*.py into tcms_settings_dir
```

**Structure Decision**: Single Django monolith (upstream) plus one overlay app in
`plugins/` (all customisations live there, each named `lumin8_*`; installed with
`pip install -e plugins`). Moved to `plugins/` at the user's request (2026-12-11), the settings glue
included (`plugins/tcms_settings_dir/`, copied into the stock package by the image), as
constitution v1.1.0 now requires; nothing under `tcms/` is touched. Everything is wired
through `tcms_settings_dir/`, and nothing is added under `tcms/`.

## Key Design Notes (for task generation)

1. **conf.apply is the only entry point**. It returns quietly when no Azure variables
   are present. It raises `ImproperlyConfigured` that names the variable (never its
   value) on bad input, and it only rewires storage, URLs and middleware when
   `KIWI_FILE_STORAGE=azure`. It must not import Django models.
2. **Storage.url(name)** returns `settings.MEDIA_URL + quote(name)` (no prefix,
   relative), which keeps templates and RPC URLs identical to local storage.
3. **Error translation**: wrap every SDK call. Connection, authentication, 401/403 and 5xx
   errors become `StorageUnavailable` (chained, logged once with the account and
   container name, no secrets). A 404 becomes `FileNotFoundError` or `False`.
4. **Upload writes** use `content_type=application/octet-stream` and a locally
   computed `content_md5`. `overwrite=False` for app uploads, because
   `get_available_name` already guarantees a unique name.
5. **Strict delete wrapper**: runs inside `transaction.atomic()`. On failure it rolls
   back, drops the success message upstream already queued (reads it from the
   messages storage) and adds an error message instead.
6. **Signal wrappers**: in `ready()`, for each sender in {TestPlan, TestCase, TestRun,
   TestExecution, Bug (when the app is installed)}, call
   `pre_delete.disconnect(tcms.signals.handle_attachments_pre_delete, sender=S)` and
   connect `lumin8_storage.signals.tolerant_attachments_pre_delete`. Only do this when
   Azure is active.
7. **Startup probe**: when Azure is active and `startup_probe=True`, `ready()` calls
   `get_container_properties(timeout=5)` in every process (no per-command detection).
   Unreachable → log ERROR and continue (FR-016b). Reachable but public → raise
   `ImproperlyConfigured` naming the container (FR-008). Disable with
   `KIWI_AZURE_STORAGE_STARTUP_PROBE=false` to diagnose with `check_azure_storage`.
8. **Migration ordering**: for each row, check the source first; when the source is
   missing, a present blob counts as skipped (`azure-only`), so re-runs after the
   switch stay at `failed=0` (SC-005).
9. **Strict delete logging**: in strict mode log a leftover only when no strict
   tracker is active (RPC path). The UI delete view rolls back instead, so it logs
   nothing.
10. **Web server limits** (R8a): upstream nginx caps request bodies at 10 MB and uWSGI
    `harakiri=30`. The overlay does not change them. The README documents mounted
    overrides for larger uploads, and SC-004 is measured through nginx.
11. **Composing with future overlays**: `lumin8_storage` owns `ROOT_URLCONF` while
    Azure is active. A future `lumin8_ui` overlay must add routes through the
    `kiwitcms.plugins` entry point (loaded by `tcms.urls`, which this urlconf
    includes) and must not set `ROOT_URLCONF` itself.
12. **Path safety in ServeUpload**: normalise with `posixpath.normpath`, then reject
   empty paths, a leading `/`, `..` and NUL before building the blob name.

## Complexity Tracking

No constitution violations, so nothing to justify.

| Decision worth flagging | Why | Simpler alternative rejected because |
|-------------------------|-----|--------------------------------------|
| Own Storage class instead of `django-storages` | django-storages 1.14.6 declares Django ≤ 5.1 support, and nearly every method needs overriding anyway | Subclassing still carries the compatibility risk and the extra dependency |
| ROOT_URLCONF override | The only way to own `/uploads/` and `/attachments/delete/` without editing `tcms/urls.py` | A plugin entry point cannot shadow `attachments/delete/` and needs packaging metadata |
| Disconnecting and reconnecting upstream signal receivers (needs explicit reviewer sign-off under Principle II: public Django API, not monkey-patching) | Needed for the tolerant cascade delete (clarification Q5) | Editing `tcms/signals.py` would violate Principle I |
