---

description: "Task list for Azure Blob Storage for Uploaded Files"
---

# Tasks: Azure Blob Storage for Uploaded Files

**Input**: Design documents from `specs/001-azure-blob-storage/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Included. Constitution Principle V requires overlay tests for new views and
logic, and plan.md lists the test modules.

**Organization**: Tasks grouped by user story. All code lives in overlay app
`plugins/lumin8_storage/` at repo root plus `plugins/tcms_settings_dir/lumin8_azure_storage.py`.
**No file under `tcms/` may be edited** (Constitution I).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on incomplete tasks)
- **[Story]**: US1–US4 from spec.md

## Reference cheat-sheet (read before starting)

- Env vars, activation rules, error message format: `contracts/configuration.md`
- HTTP behaviour (`/uploads/`, `/attachments/delete/`, upload failures): `contracts/http.md`
- Commands: `contracts/management-commands.md`
- Config fields + validation regexes, blob attributes, delete modes: `data-model.md`
- Design decisions R1–R11 (why own Storage class, ROOT_URLCONF override, etc.): `research.md`
- Upstream code reused (do not modify): `attachments.views.delete_attachment`,
  `attachments.views.remove_file_from_disk`, `tcms.signals.handle_attachments_pre_delete`,
  `tcms.utils.secrets.get_secret`, `tcms.core.views.server_error`
- Test command: `./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings`

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Overlay skeleton, dependencies, wiring file

- [X] T001 Create overlay package skeleton: `plugins/lumin8_storage/__init__.py`, `plugins/lumin8_storage/management/__init__.py`, `plugins/lumin8_storage/management/commands/__init__.py`, `plugins/lumin8_storage/tests/__init__.py` (empty files)
- [X] T002 [P] Pin `azure-storage-blob==12.31.1` and `azure-identity==1.27.1` in `plugins/pyproject.toml` (originally `requirements/lumin8_storage.txt`); install into the dev environment with `pip install -e plugins`
- [X] T003 [P] Create `plugins/tcms_settings_dir/lumin8_azure_storage.py` containing only: `import os`, `from lumin8_storage import conf`, `conf.apply(globals(), os.environ)` (executed by upstream `import_local_settings` into product settings globals)
- [X] T004 [P] Create `plugins/lumin8_storage/apps.py` with `Lumin8StorageConfig(AppConfig)` (`name = "lumin8_storage"`, `default_auto_field` not needed, empty `ready()` placeholder to be filled in later tasks)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Config parsing, exception type, Azure client factory with error translation, test harness. Every story depends on these.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [X] T005 [P] Create `plugins/lumin8_storage/exceptions.py` with `StorageUnavailable(Exception)` whose default message is exactly `"File storage is temporarily unavailable. Please try again later."` (see data-model.md → StorageUnavailable)
- [X] T006 Implement `plugins/lumin8_storage/conf.py`: frozen dataclass `StorageConfig` with every field in data-model.md (secrets masked as `"***"` in `__repr__`), plus `load(environ) -> StorageConfig | None` that reads every variable in contracts/configuration.md (secrets via `tcms.utils.secrets.get_secret`), returns `None` when no `KIWI_AZURE_STORAGE_*` variable is set, and validates using the data-model.md rules (account name regex, container regex, prefix has no `..` or leading `/` and gets a trailing `/`, auth in {account_key, managed_identity}, https endpoint unless loopback host or `KIWI_AZURE_STORAGE_ALLOW_HTTP=true`, positive int timeouts, `KIWI_FILE_STORAGE` in {local, azure}). Every error raises `django.core.exceptions.ImproperlyConfigured("<VARIABLE> <problem>")` and never contains the value. No Django model imports at module level.
- [X] T007 Add `apply(scope, environ)` to `plugins/lumin8_storage/conf.py` per contracts/configuration.md activation table: config absent + local → no-op; config present → add `"lumin8_storage"` to `scope["INSTALLED_APPS"]` (new list, not in-place mutation of upstream list) and set `scope["LUMIN8_AZURE_STORAGE"]`; when `KIWI_FILE_STORAGE=azure` also set `scope["STORAGES"]["default"] = {"BACKEND": "lumin8_storage.storage.AzureBlobStorage"}` (copy the dict first), append `"lumin8_storage.middleware.StorageUnavailableMiddleware"` to `MIDDLEWARE`, and set `ROOT_URLCONF = "lumin8_storage.urls"`; `azure` with config absent → raise `ImproperlyConfigured` naming the first missing required variable
- [X] T008 Implement client factory and error translation in `plugins/lumin8_storage/storage.py`: `build_container_client(config) -> ContainerClient` (endpoint = `config.endpoint` or `https://<account>.blob.core.windows.net`; credential = connection string (`BlobServiceClient.from_connection_string`) / `{"account_name", "account_key"}` dict / `ManagedIdentityCredential(client_id=...)`, or `WorkloadIdentityCredential()` when env `AZURE_FEDERATED_TOKEN_FILE` is set; pass `audience` when configured; `retry_total=2`, `connection_timeout=config.connect_timeout`, `read_timeout=config.read_timeout`, `max_chunk_get_size=1024*1024`, `max_single_put_size=4*1024*1024`) and a context manager `translate_errors(op, name)` that maps `ServiceRequestError`, `ServiceResponseError`, `ClientAuthenticationError` and `HttpResponseError` with status 401, 403 or ≥ 500 to `StorageUnavailable` (`raise ... from err`), logging once at ERROR on logger `lumin8_storage` with op, blob name, account, container and no secrets; `ResourceNotFoundError` is re-raised as-is
- [X] T009 [P] Create `plugins/lumin8_storage/delete_mode.py`: `ContextVar("lumin8_delete_mode", default="strict")`; context manager `tolerant()`; context manager `strict_tracking()` that yields a mutable record and exposes `record_failure(name)` / `failed()`; logger `lumin8_storage.leftover` with helper `log_leftover(name, reason)` logging at ERROR `"leftover blob: <name> (<reason>)"`
- [X] T010 [P] Create `plugins/lumin8_storage/tests/fakes.py`: in-memory `FakeContainerClient` implementing the subset used by the storage (`get_blob_client` → fake BlobClient with `upload_blob(data, overwrite, content_settings)`, `download_blob()` returning an object with `.chunks()` and `.readall()`, `exists()`, `get_blob_properties()` (size, etag, last_modified, content_settings.content_md5), `delete_blob()`), `delete_blob(name)`, `get_container_properties()` (with `public_access`), `list_blobs()`, plus a switch `fail_with(exc)` that makes every call raise the given azure exception, and a `set_public(bool)` toggle for `public_access`. In the same file add `FakeAzureMixin` (for `django.test.TestCase` subclasses): `setUp` creates a fresh `FakeContainerClient`, patches `lumin8_storage.storage.build_container_client` to return it, and resets the storage client cache (`default_storage._wrapped = empty` from `django.utils.functional`, plus clear any cached `client` on `AzureBlobStorage`) so no test ever opens a network connection; `tearDown` undoes the patch. Every non-Azurite overlay test class MUST use this mixin.
- [X] T011 Create `plugins/lumin8_storage/tests/settings.py`: `from tcms.settings.test import *`, set the Azure env vars in a local dict (account `devstoreaccount1`, dummy base64 key, container `kiwi-test`, endpoint from `LUMIN8_AZURITE_URL` or `http://127.0.0.1:10000/devstoreaccount1`, `KIWI_AZURE_STORAGE_ALLOW_HTTP=true`, `KIWI_AZURE_STORAGE_STARTUP_PROBE=false`, `KIWI_FILE_STORAGE=azure`) merged over `os.environ`, then `conf.apply(globals(), env)`. Also create `plugins/lumin8_storage/settings_devel.py`: `from tcms.settings.devel import *` + `conf.apply(globals(), os.environ)`
- [X] T012 [P] Write `plugins/lumin8_storage/tests/test_conf.py`: table-driven tests for `conf.load`/`conf.apply` covering no vars → no-op (FR-002), present + local → app only, azure → STORAGES/MIDDLEWARE/ROOT_URLCONF set, each invalid value → `ImproperlyConfigured` naming the variable and not containing the secret/value (FR-006, FR-016a), http endpoint rejected except loopback/allow flag, both auth modes accepted (FR-005), repr masks secrets, `STORAGES["staticfiles"]` unchanged in every activation mode (FR-018)
- [X] T013 [P] Write `plugins/lumin8_storage/tests/test_client.py`: (a) `translate_errors` maps each azure exception class to `StorageUnavailable`, keeps `ResourceNotFoundError`, and log output contains no account key or connection string; (b) `build_container_client` credential selection with `BlobServiceClient`/credential classes patched: account name + key → dict credential and default `https://<account>.blob.core.windows.net`; connection string → `from_connection_string`; managed identity without/with client ID → `ManagedIdentityCredential()` / `ManagedIdentityCredential(client_id=...)`; managed identity with `AZURE_FEDERATED_TOKEN_FILE` set → `WorkloadIdentityCredential`; custom endpoint and `audience` passed through; retry/timeout/chunk kwargs present (FR-004, FR-005)

**Checkpoint**: `./manage.py test lumin8_storage.tests.test_conf lumin8_storage.tests.test_client --settings=lumin8_storage.tests.settings` passes

---

## Phase 3: User Story 1 - Operator stores new uploads in Azure (Priority: P1) 🎯 MVP

**Goal**: With `KIWI_FILE_STORAGE=azure`, every upload (web UI, RPC, Markdown editor) goes to the container, downloads stay byte-identical for permitted users, delete removes the blob, and the default stays local.

**Independent Test**: Against Azurite: upload via UI, `TestCase.add_attachment` RPC and `User.add_attachment`; confirm the blobs exist and nothing is written under MEDIA_ROOT; download each as a permitted user; delete one and confirm the blob is gone; unset the vars and confirm stock behaviour.

### Tests for User Story 1

- [X] T014 [P] [US1] Write `plugins/lumin8_storage/tests/test_storage.py` (using `FakeContainerClient` patched into `build_container_client`): `save()` stores under `prefix + name` with `content_type=application/octet-stream` and a correct `content_md5`; saving the same name twice yields two distinct names (FR-011); `url(name)` == `settings.MEDIA_URL + quote(name)` and never contains the account host; `exists/size/get_modified_time` work; `delete()` removes the blob and ignores already-missing blobs; `_open()` returns readable content
- [X] T015 [P] [US1] Write `plugins/lumin8_storage/tests/test_uploads.py`: through the Django test client (logged-in user with add/view perms) POST a file to `attachments:add` for a TestCase, call RPC `TestCase.add_attachment` and `User.add_attachment` (use upstream `tcms.rpc.tests.utils` helpers or `tcms_api`-style JSON-RPC POST to `/json-rpc/`); assert an `Attachment` row exists, the fake container has the blob, RPC-returned `url` starts with `/uploads/`, `GET` of that URL returns identical bytes, and `attachments:delete` removes both row and blob; also an upload of `FILE_UPLOAD_MAX_SIZE + 1` bytes is rejected with no blob written and no row created, while exactly `FILE_UPLOAD_MAX_SIZE` bytes succeeds (FR-003, FR-010, FR-012, FR-013)

### Implementation for User Story 1

- [X] T016 [US1] Implement `AzureBlobStorage(django.core.files.storage.Storage)` in `plugins/lumin8_storage/storage.py` (decorate with `@deconstructible`): lazy `client` property from `settings.LUMIN8_AZURE_STORAGE` via `build_container_client`; `_blob(name)` = config.prefix + name; `_save(name, content)` uploads with `overwrite=False`, `ContentSettings(content_type="application/octet-stream", content_md5=<md5 computed while reading chunks>)`, `max_concurrency=2`; `_open(name, mode="rb")` returns `ContentFile(download_blob().readall(), name=name)` (only used by migration/tests; streaming lives in `open_stream`); `exists`, `size`, `get_modified_time`, `delete` (swallow `ResourceNotFoundError`); `url(name)` → `settings.MEDIA_URL + urllib.parse.quote(name)`; `open_stream(name)` → `(properties, chunk_iterator)` via `download_blob(max_concurrency=1).chunks()`; every SDK call is wrapped in `translate_errors`. Leave delete-mode handling for T040.
- [X] T017 [P] [US1] Implement `plugins/lumin8_storage/content_types.py`: `INLINE_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}`; `serving_type(name) -> str` returns the matching image type (case-insensitive extension) or `"text/plain; charset=utf-8"`; SVG and everything else maps to text/plain (FR-009)
- [X] T018 [US1] Implement `ServeUpload` view in `plugins/lumin8_storage/views.py` per contracts/http.md: `@method_decorator(permission_required("attachments.view_attachment", raise_exception=True), name="dispatch")`, GET only; calls `default_storage.open_stream(path)`; returns `StreamingHttpResponse(chunks)` with `Content-Type` from `serving_type`, `Content-Disposition: inline; filename*=UTF-8''<quote(basename)>`, `Content-Length`, `ETag`, `Last-Modified` (`django.utils.http.http_date`), `Cache-Control: private, no-cache`, `Content-Security-Policy: default-src 'none'; sandbox`; returns `HttpResponseNotModified` when `If-None-Match` matches the ETag; raises `Http404` on `ResourceNotFoundError`
- [X] T019 [US1] Create `plugins/lumin8_storage/urls.py`: `prefix = re.escape(settings.MEDIA_URL.lstrip("/"))`; `urlpatterns = [re_path(rf"^{prefix}(?P<path>.+)$", views.ServeUpload.as_view(), name="lumin8-uploads"), re_path(r"", include("tcms.urls"))]`; `handler500 = "tcms.core.views.server_error"` (the attachment-delete route is added in T041)
- [X] T020 [US1] Write `plugins/lumin8_storage/tests/test_urls.py`: under test settings `resolve("/uploads/attachments/x.txt")` hits `ServeUpload`; `reverse("attachments:delete", args=[1])`, `reverse("core-views-index")` and `reverse("json-rpc")` still resolve; `lumin8_storage.urls.handler500 == "tcms.core.views.server_error"`; `./manage.py check --settings=lumin8_storage.tests.settings` exits 0
- [ ] T021 [US1] Run T014 + T015, fix until green; then run the Azurite flow from quickstart.md §1–§2 (US1 row) by hand and record the result in the PR description

**Checkpoint**: US1 works end-to-end. MVP: new uploads land in Azure and download correctly.

---

## Phase 4: User Story 2 - Downloads stay protected (Priority: P1)

**Goal**: No unauthorised read path (app or direct Azure), inert delivery for unsafe types, no Azure URL ever exposed, memory-bounded streaming.

**Independent Test**: As anonymous, as a user without `view_attachment`, and as a permitted user, request `/uploads/<blob>`; check status codes, headers for `.svg`/`.html`/`.png`; confirm no Azure host in page HTML or RPC output; a public container is flagged by the check command.

### Tests for User Story 2

- [X] T022 [P] [US2] Write `plugins/lumin8_storage/tests/test_views.py`: anonymous → 403; logged in without `attachments.view_attachment` → 403; permitted → 200 with body streamed; `.png/.jpg/.jpeg/.gif/.webp` (incl. upper-case extensions) → image types; `.svg`, `.html`, `.js`, no extension → `text/plain; charset=utf-8`; every 200 has `X-Content-Type-Options: nosniff`, CSP `default-src 'none'; sandbox`, `Content-Disposition` with `filename*=UTF-8''` and non-ASCII names encoded; `If-None-Match` → 304; missing blob → 404; path traversal inputs (`../x`, `%2e%2e/x`, `/etc/passwd`, `a/../../b`, NUL) → 404 and the fake client is never called with them (FR-007, FR-009, FR-010)
- [X] T023 [P] [US2] Write `plugins/lumin8_storage/tests/test_no_azure_urls.py`: render a TestCase page with an attachment and call RPC `TestCase.list_attachments`; assert neither contains `blob.core.windows.net`, the configured endpoint host, `sig=` or `se=` (FR-009a)

### Implementation for User Story 2

- [X] T024 [US2] Add path safety to `ServeUpload` in `plugins/lumin8_storage/views.py`: `path = unquote(path)`; reject when empty, starting with `/`, containing `\x00`, or when `posixpath.normpath(path)` differs from `path` or starts with `..` → `Http404` before any storage call
- [X] T025 [US2] Add `StorageUnavailable` handling to `ServeUpload` in `plugins/lumin8_storage/views.py`: return `HttpResponse(<message>, status=503, content_type="text/plain; charset=utf-8")` with `Retry-After: 30` (contracts/http.md)
- [X] T026 [US2] Add container public-access check helper `container_is_private(client) -> bool` in `plugins/lumin8_storage/storage.py` (`get_container_properties().public_access is None`), used by T034 and T037
- [X] T027 [P] [US2] Write the Azurite integration suite in `plugins/lumin8_storage/tests/test_azurite.py` (all classes skipped unless `LUMIN8_AZURITE_URL` is set; `setUpClass` creates a uniquely named private container and `tearDownClass` deletes it; no `FakeAzureMixin`): (a) UI upload, RPC upload, download byte-identical, attachment delete removes the blob; (b) `migrate_uploads_to_azure` against a tmp source dir run twice → second run `copied=0 failed=0`; (c) `check_azure_storage` exits 0 on the private container and reports `PUBLIC_ACCESS` after setting public access on a second container; (d) a 100 MB random blob GET through the test client: consume `streaming_content`, sha256 equality, `tracemalloc` peak growth < 10 MB; 10 concurrent downloads (ThreadPoolExecutor) all succeed (FR-004a, FR-008, FR-009b, SC-004a)
- [X] T028 [US2] Run T022, T023, T027 and fix until green

**Checkpoint**: US1 + US2 = shippable P1 scope with security parity.

---

## Phase 5: User Story 3 - Operator moves existing files to Azure (Priority: P2)

**Goal**: An idempotent, verifiable command copies every existing attachment from local disk to the container.

**Independent Test**: Create attachments on local storage (`KIWI_FILE_STORAGE=local`, Azure vars set), run `migrate_uploads_to_azure`, run it again, switch to azure, download all.

### Tests for User Story 3

- [X] T029 [P] [US3] Write `plugins/lumin8_storage/tests/test_migrate.py` (tmp dir as `--source`, fake container): first run copies N and exits 0; second run skips N and copies 0; after deleting a source file whose blob exists (simulates an upload made after the switch) a run reports it as skipped and still exits 0 with `failed=0`; a corrupted or partial blob (size/MD5 mismatch) is re-uploaded; a source file missing with no blob → `failed missing-source` and exit 1; `--dry-run` writes nothing but reports counts; source files untouched (mtime and content); output has `copied=… skipped=… failed=…` and `FAILED <id> <name> <reason>` lines (FR-015, SC-005)

### Implementation for User Story 3

- [X] T030 [US3] Add `upload_from_path(name, path, overwrite)` and `blob_matches(name, size, md5) -> bool` to `AzureBlobStorage` in `plugins/lumin8_storage/storage.py` (stream from disk with a locally computed MD5 set in `content_settings`; `blob_matches` returns False on `ResourceNotFoundError`). They must work when Azure is not the default storage: construct with `AzureBlobStorage()` explicitly.
- [X] T031 [US3] Implement `plugins/lumin8_storage/management/commands/migrate_uploads_to_azure.py` per contracts/management-commands.md: options `--source` (default `settings.MEDIA_ROOT`) and `--dry-run`; iterate `Attachment.objects.order_by("id").iterator()`; per row: if the source file is missing → skipped (`azure-only`) when the blob exists, else failed `missing-source`; otherwise compute local size + MD5, skip when `blob_matches`, else `upload_from_path(overwrite=True)` then re-verify (`verify-mismatch` on failure); catch `StorageUnavailable`/IO errors per file as `upload-error`; progress every 100 rows at verbosity ≥ 1; print the summary and failure lines; `sys.exit(1)` (raise `CommandError` with returncode 1) when any failed; error out clearly when `settings.LUMIN8_AZURE_STORAGE` is missing
- [ ] T032 [US3] Run T029 and fix until green; run the quickstart.md US3 row against Azurite

**Checkpoint**: Existing installs can adopt Azure without losing history.

---

## Phase 6: User Story 4 - Clear feedback on misconfiguration and outages (Priority: P3)

**Goal**: Fail fast on bad config, start despite outages, friendly errors for upload and delete, a tolerant cascade delete with leftover logging, and a diagnostic command.

**Independent Test**: Start with missing container var → refuses, naming it. Stop Azurite → app starts with ERROR log; upload → friendly error and no row; delete single attachment → refused, row kept; delete test case → succeeds, leftover logged. `check_azure_storage` reports a bad key / missing container / public container.

### Tests for User Story 4

- [X] T033 [P] [US4] Write `plugins/lumin8_storage/tests/test_middleware.py` (fake container in `fail_with(ServiceRequestError)` mode): UI upload with `X-Return-Form-Errors` → 400 JSON `{"attachment_file": [<message>]}`; plain form POST → redirect to `next` with error message; JSON-RPC `TestCase.add_attachment` → RPC error containing the message; in all cases `Attachment.objects.count()` unchanged (FR-014)
- [X] T034 [P] [US4] Write `plugins/lumin8_storage/tests/test_check_command.py`: all OK → exit 0 with `OK` lines; auth failure → `FAIL credential`; missing container → `FAIL container`; public container → `FAIL public access`; write/read/delete permission failure names the operation; output never contains the key or connection string (FR-016, SC-007)
- [X] T035 [P] [US4] Write `plugins/lumin8_storage/tests/test_delete.py`: (a) Azure down on `exists()` → GET `attachments:delete` redirects with error message, row and blob kept, no success message; (b) `exists()` OK but `delete()` fails → transaction rolled back, row kept, error message (FR-012a); (c) Azure down while deleting a TestCase, TestPlan, TestRun, TestExecution and Bug with attachments → parent deleted, attachment rows deleted, `lumin8_storage.leftover` ERROR log lists each blob name (FR-012b); (d) blob already missing → delete succeeds; (e) RPC `Attachment.remove_attachment` with `exists()` OK but `delete()` failing → row deleted (accepted exception in FR-012a) and exactly one `lumin8_storage.leftover` ERROR line; (f) the strict UI-path failures in (a) and (b) produce **no** leftover log line
- [X] T036 [P] [US4] Write `plugins/lumin8_storage/tests/test_startup.py`: `conf.apply` with `KIWI_FILE_STORAGE=azure` and no container → `ImproperlyConfigured` naming `KIWI_AZURE_STORAGE_CONTAINER`; `AppConfig.ready()` probe with failing client logs ERROR and does not raise; probe with a public container raises `ImproperlyConfigured` naming the container (FR-008); probe skipped when `startup_probe=False` (FR-016a, FR-016b)

### Implementation for User Story 4

- [X] T037 [US4] Implement `plugins/lumin8_storage/management/commands/check_azure_storage.py` per contracts/management-commands.md: steps credential → container → public access → write/read/compare/delete of `<prefix>.lumin8-healthcheck/<uuid4>`; print `OK   <step>` / `FAIL <step>: <reason>`; exit 2 on failure; never print secrets
- [X] T038 [US4] Implement `StorageUnavailableMiddleware` in `plugins/lumin8_storage/middleware.py`: `process_exception(request, exc)` handles only `StorageUnavailable`; with `X-Return-Form-Errors` header → `JsonResponse({"attachment_file": [str(exc)]}, status=400)`; for any other request under `/attachments/` → `messages.error(request, str(exc))` + `HttpResponseRedirect(request.POST.get("next") or request.GET.get("next") or "/")`; otherwise a 503 plain-text response with `Retry-After: 30`. Make sure the `StorageUnavailable` message text is what modernrpc returns for RPC calls (raised through `tcms.rpc.utils.add_attachment` unchanged).
- [X] T039 [US4] Add the startup probe to `ready()` in `plugins/lumin8_storage/apps.py`: only when `settings.LUMIN8_AZURE_STORAGE.active` and `startup_probe`; call `get_container_properties(timeout=5)` inside try/except; ERROR log on `StorageUnavailable`/azure errors and continue (FR-016b); when the call succeeds and `public_access` is not None raise `ImproperlyConfigured(f"KIWI_AZURE_STORAGE_CONTAINER {name} allows public access; make it private")` (FR-008). Runs in every process (no per-command detection)
- [X] T040 [US4] Add delete-mode behaviour to `AzureBlobStorage` in `plugins/lumin8_storage/storage.py` using `plugins/lumin8_storage/delete_mode.py`: in `exists()` and `delete()`, on `StorageUnavailable` → if mode is tolerant: `log_leftover(name, "storage unavailable")`, then `exists()` returns False and `delete()` returns; if strict and a strict tracker is active (overlay delete view): `record_failure(name)` and re-raise, with **no** leftover log (the view rolls back); if strict and no tracker is active (RPC path, where upstream swallows `delete()` errors): `log_leftover(name, "storage unavailable")` only from `delete()`, then re-raise. Cover all four branches in T035
- [X] T041 [US4] Implement `delete_attachment_strict(request, attachment_pk)` in `plugins/lumin8_storage/views.py`: inside `delete_mode.strict_tracking()` and `transaction.atomic()`, call upstream `attachments.views.delete_attachment(request, attachment_pk)`; on `StorageUnavailable`, or when the tracking record shows a failure, call `transaction.set_rollback(True)`, discard queued messages (iterate `messages.get_messages(request)` so they are consumed), add `messages.error(request, <message>)`, and redirect to `request.GET.get("next") or "/"`; otherwise return the upstream response. Register `re_path(r"^attachments/delete/(?P<attachment_pk>\d+)/$", views.delete_attachment_strict)` in `plugins/lumin8_storage/urls.py` before the `include("tcms.urls")` line
- [X] T042 [US4] Implement `tolerant_attachments_pre_delete(sender, **kwargs)` in `plugins/lumin8_storage/signals.py` (wraps `tcms.signals.handle_attachments_pre_delete` inside `delete_mode.tolerant()`), and in `ready()` of `plugins/lumin8_storage/apps.py` (Azure active only), for each of `tcms.testplans.models.TestPlan`, `tcms.testcases.models.TestCase`, `tcms.testruns.models.TestRun`, `tcms.testruns.models.TestExecution`, and `tcms.bugs.models.Bug` when `"tcms.bugs.apps.AppConfig" in settings.INSTALLED_APPS`: `pre_delete.disconnect(tcms.signals.handle_attachments_pre_delete, sender=S)` and `pre_delete.connect(tolerant_attachments_pre_delete, sender=S, dispatch_uid=f"lumin8-tolerant-{S.__name__}")`. Assert in a test that `disconnect` returned True for each, so the code notices if upstream renames the receiver.
- [ ] T043 [US4] Run T033–T036 and fix until green; run the quickstart.md US4 row against Azurite (stop the container mid-test)

**Checkpoint**: All four stories done and independently verified.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [X] T044 [P] Create `plugins/lumin8_kiwitcms.Dockerfile` (originally `Dockerfile.lumin8` at repo root): `FROM pub.kiwitcms.eu/kiwitcms/kiwitcms:latest`; `RUN /venv/bin/pip install --no-cache-dir plugins/`; copy `plugins/tcms_settings_dir/lumin8_azure_storage.py` into the image's site-packages (confirm the exact site-packages path with `docker run --rm <image> /venv/bin/python -c "import site; print(site.getsitepackages())"`)
- [X] T045 [P] Write operator documentation `plugins/lumin8_storage/README.md`: env var table (from contracts/configuration.md), managed identity role (`Storage Blob Data Contributor`), private container requirement, migration procedure (migrate → re-run → switch → re-run for late uploads → verify → remove volume), rollback and its limitation, leftover-blob log meaning, the unsupported `Attachment.attach_to(update_path=True)`, the public-container refusal and how to diagnose it (`KIWI_AZURE_STORAGE_STARTUP_PROBE=false` + `check_azure_storage`), and web server limits: stock nginx `client_max_body_size 10m` caps uploads (about 7 MB for RPC base64) and uWSGI `harakiri=30`, with a docker-compose example that mounts override files to raise both for larger uploads, plus a capacity note that each download occupies a uWSGI worker while it is read from Azure
- [X] T046 [P] Run linters on the overlay and fix: `black --check lumin8_storage plugins/tcms_settings_dir/lumin8_azure_storage.py`, `isort --check-only lumin8_storage`, `flake8 lumin8_storage`, `pylint --load-plugins=kiwi_lint lumin8_storage` (Constitution V)
- [ ] T047 Run upstream suite unchanged with Azure off: `make test` (SC-006) and confirm `git diff --stat main -- tcms/` is empty (Constitution I). Then verify stock behaviour with the overlay disabled (constitution Development Workflow): run with `tcms.settings.product`, `plugins/tcms_settings_dir/lumin8_azure_storage.py` present and no `KIWI_AZURE_STORAGE_*` variables; confirm `lumin8_storage` is not in `INSTALLED_APPS`, `ROOT_URLCONF == "tcms.urls"`, and the dashboard, a test case page and an attachment download through the stock nginx path all work. Record the result and request explicit reviewer sign-off on the signal disconnect/reconnect (Principle II) in the PR description
- [ ] T048 Measure SC-004 with the image from T044 (traffic through the stock nginx + uWSGI, not the Django test client), application and storage account in the same Azure region (or Azurite on the same host for a local baseline): 5 MB upload + download < 5 s each, plus one 100 MB download completing without a uWSGI harakiri kill; record the numbers in the PR description
- [ ] T049 Walk through `specs/001-azure-blob-storage/quickstart.md` end to end on a clean environment, then fix any step that drifted from the implementation

---

## Dependencies & Execution Order

### Phase dependencies

- **Setup (P1)** → **Foundational (P2)** → user stories → **Polish**
- **US1** depends on Foundational only.
- **US2** depends on US1 (hardens `ServeUpload` from T018).
- **US3** depends on Foundational + T016 (storage class); independent of US2/US4.
- **US4** depends on US1 (T016, T018, T019); T040 modifies `storage.py` after T016/T030.
- Polish depends on all stories it documents or packages.

### Story completion order

```text
Setup → Foundational → US1 ─┬─▶ US2 ──┐
                            ├─▶ US3 ──┼─▶ Polish
                            └─▶ US4 ──┘
```

### Within each story

Tests are written first and must fail, then implementation, then the "run and fix" task.
Tasks that touch the same file run sequentially: `storage.py` T008 → T016 → T026 → T030 → T040; `views.py` T018 → T024 → T025 → T041; `apps.py` T004 → T039 → T042; `urls.py` T019 → T041.

---

## Parallel Examples

### Foundational

```text
T005 exceptions.py | T009 delete_mode.py | T010 tests/fakes.py
then: T012 test_conf.py | T013 test_client.py   (after T006–T008)
```

### User Story 1

```text
T014 test_storage.py | T015 test_uploads.py | T017 content_types.py
then: T016 → T018 → T019 → T020 → T021
```

### User Story 2

```text
T022 test_views.py | T023 test_no_azure_urls.py | T027 test_azurite.py
```

### After US1, stories in parallel (different files, mostly)

```text
Dev A: US2 (views.py hardening)
Dev B: US3 (migrate command; storage.py T030)
Dev C: US4 tests T033–T036, then implementation once T030 has landed in storage.py
```

### Polish

```text
T044 plugins/lumin8_kiwitcms.Dockerfile | T045 README.md | T046 lint
```

---

## Implementation Strategy

### MVP first

1. Phase 1 + Phase 2.
2. Phase 3 (US1). **Stop and validate** against Azurite.
3. Phase 4 (US2) before any real deployment: US1 + US2 together form the minimum
   releasable scope, because shipping without the security parity checks is not allowed.

### Incremental delivery

1. US1 + US2 → deploy for fresh installs.
2. US3 → existing installs can migrate.
3. US4 → operational hardening (outage UX, diagnostics).
4. Polish → packaging, docs, perf numbers.

---

## Notes

- Never edit `tcms/`. If a task seems to need it, stop and raise it in Complexity Tracking first.
- Never log or print `KIWI_AZURE_STORAGE_ACCOUNT_KEY` / `KIWI_AZURE_STORAGE_CONNECTION_STRING` values.
- Commit after each task or logical group.
