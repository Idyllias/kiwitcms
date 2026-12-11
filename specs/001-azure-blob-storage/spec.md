# Feature Specification: Azure Blob Storage for Uploaded Files

**Feature Branch**: `001-azure-blob-storage`  
**Created**: 2026-12-11  
**Status**: Draft  
**Input**: User description: "need azure blob storage support"

## Context

Today every file users upload to Kiwi TCMS (attachments on test plans, test cases,
test runs, executions and bugs, whether added through the web UI or the API) is
written to a local disk volume on the application server. Downloads are protected:
a user needs the "view attachment" permission, and files are always delivered as
plain, non-executable content so an uploaded file can never run in the viewer's
browser. Local disk storage ties uploads to one server, complicates backups and
scaling, and is a poor fit for deployments hosted on Microsoft Azure.

This feature lets an operator store uploaded files in an Azure Blob Storage
container instead of local disk, chosen through deployment configuration, while
keeping the existing user experience and protections unchanged.

## Clarifications

### Session 2026-12-11

- Q: How are files delivered to permitted users? → A: Streamed through Kiwi TCMS;
  no direct or time-limited Azure link is ever exposed.
- Q: Which Azure credential types are supported? → A: Account key / connection
  string and Azure managed identity. SAS tokens and service principals are out of scope.
- Q: Startup behaviour when Azure is selected but misconfigured or unreachable? → A:
  Refuse to start on missing/malformed settings; if only unreachable, start, log an
  error, and fail uploads until Azure recovers. Never silently fall back to local disk.
- Q: Must images pasted into the Markdown editor still display inline? → A: Yes for
  PNG, JPEG, GIF, WebP only; all other types (SVG included) and direct opens remain
  inert plain text or download.
- Q: Support non-default Azure endpoints? → A: Yes, an optional endpoint URL setting
  (Azurite emulator, private endpoints, sovereign clouds); default is the public
  Azure endpoint derived from the account.
- Q: Large-file guarantee given downloads stream through the app? → A: Downloads
  stream in chunks without whole-file memory buffering; files up to 100 MB supported
  when the operator raises the upload limit.
- Q: Deletion behaviour while Azure is unreachable? → A: Direct attachment delete
  fails with a message and changes nothing; deleting a parent object (test plan, test
  case, run, execution, bug) proceeds and logs leftover file paths for operator cleanup.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Operator stores new uploads in Azure (Priority: P1)

A system operator running Kiwi TCMS on Azure configures the deployment with an Azure
storage account and container. After restart, every file users upload is saved to
that container instead of the server's disk, and users can view and download those
files exactly as before.

**Why this priority**: Core value of the feature. Without it nothing else matters.
Delivers durable, server-independent file storage for Azure-hosted deployments.

**Independent Test**: Configure a deployment against a test container, upload an
attachment to a test case via the web UI and one via the API, confirm both appear in
the container (not on local disk) and both download with identical content.

**Acceptance Scenarios**:

1. **Given** Azure storage is configured and the application is running, **When** a
   user attaches a file to a test case through the web UI, **Then** the file is stored
   in the configured container and the attachment appears in the test case's
   attachment list.
2. **Given** Azure storage is configured, **When** a client uploads an attachment
   through the API, **Then** the file is stored in the configured container and is
   retrievable through the same attachment listing as before.
3. **Given** a file stored in Azure, **When** a user with the "view attachment"
   permission opens or downloads it, **Then** they receive byte-identical content
   with the original file name.
4. **Given** a file stored in Azure, **When** a user deletes the attachment and
   deletion-from-storage is enabled, **Then** the file is removed from the container.
5. **Given** Azure storage is configured, **When** a user pastes or drags a PNG,
   JPEG, GIF or WebP image into the Markdown editor of a test plan or test case and
   saves, **Then** the image is stored in the container and displays inline in the
   rendered text for permitted users.
6. **Given** Azure storage is not configured, **When** the application starts,
   **Then** it keeps using local disk storage exactly as today (no behaviour change).

---

### User Story 2 - Downloads stay protected (Priority: P1)

A tester without permission to view attachments, or an anonymous visitor who has
obtained a file link, must not be able to read files held in Azure. Files must still
be delivered in a way that cannot execute in the browser.

**Why this priority**: Moving files to a cloud service must not weaken current access
control or expose private test artifacts publicly. Security regression would block
release.

**Independent Test**: With Azure configured, request a stored file as (a) an
anonymous visitor, (b) a logged-in user lacking the view permission, (c) a permitted
user; verify only (c) succeeds, and that an uploaded HTML/script file is delivered as
inert content.

**Acceptance Scenarios**:

1. **Given** a file stored in Azure, **When** an anonymous visitor or a user lacking
   the "view attachment" permission requests it, **Then** access is denied and no file
   content is returned.
2. **Given** the storage container, **When** anyone tries to read a file directly from
   Azure without going through Kiwi TCMS authorization, **Then** access is denied (the
   container is not publicly readable).
3. **Given** a user uploaded an HTML, script or SVG file, **When** a permitted user
   opens it, **Then** it is delivered as plain/download content and does not execute
   or render in the browser.
4. **Given** a permitted user receives a file, **When** delivery happens, **Then** the
   file content is streamed to them through Kiwi TCMS; no direct Azure link is ever
   exposed to the browser.
5. **Given** the configured container allows public access, **When** the application
   starts and can reach Azure, **Then** it refuses to start and names the container,
   and the configuration check reports the container as public.

---

### User Story 3 - Operator moves existing files to Azure (Priority: P2)

An operator with an existing deployment full of locally stored attachments switches
to Azure. They run a one-time migration that copies existing files into the container
so that old and new attachments are all available after the switch.

**Why this priority**: Existing installations cannot adopt Azure without losing access
to historic attachments. Fresh installs do not need it, so it ranks after the core
path.

**Independent Test**: On a deployment holding local attachments, run the migration,
switch configuration to Azure, and confirm every pre-existing attachment downloads
correctly; re-running the migration copies nothing new and reports no errors.

**Acceptance Scenarios**:

1. **Given** existing locally stored attachments, **When** the operator runs the
   migration, **Then** every file is copied to the container under the same relative
   path and a summary reports copied, skipped and failed counts.
2. **Given** a migration was interrupted or partly failed, **When** the operator runs
   it again, **Then** it copies only missing files and does not duplicate or corrupt
   files already copied.
3. **Given** the migration finished, **When** the operator inspects local files,
   **Then** the originals are left untouched (removal is the operator's decision).

---

### User Story 4 - Clear feedback on misconfiguration (Priority: P3)

An operator who mistypes credentials or a container name, or whose Azure account is
temporarily unreachable, gets clear diagnostics instead of silent failures or lost
uploads.

**Why this priority**: Reduces setup time and support effort, but the feature works
without it when configured correctly.

**Independent Test**: Start the application with an invalid credential and with a
non-existent container; confirm the operator sees an explicit error naming the
problem, and users attempting an upload see a friendly failure message.

**Acceptance Scenarios**:

1. **Given** invalid credentials or a missing container, **When** the operator runs
   the deployment's configuration check, **Then** it reports which setting is wrong
   without printing secret values.
2. **Given** Azure storage is selected but a required setting is missing or malformed,
   **When** the application starts, **Then** it refuses to start and names the
   offending setting.
3. **Given** valid settings but Azure is unreachable at startup, **When** the
   application starts, **Then** it starts, logs an error, and does not store uploads on
   local disk.
4. **Given** Azure is unreachable, **When** a user uploads a file, **Then** the upload
   fails with a user-friendly message, no attachment record is left pointing to a
   missing file, and the error is logged for the operator.

---

### Edge Cases

- File names with spaces, non-Latin characters, or the same name uploaded twice to the
  same object: each must store as a distinct, retrievable file. Naming matches local
  storage today: the first keeps its name, later duplicates get a short unique suffix.
- File at exactly the configured maximum upload size succeeds; one byte over is
  rejected before anything is written to Azure.
- Azure returns a transient error or throttles during upload or download: the user
  sees a failure message; partial files are not left referenced by attachments.
- Attachment record exists but the file is missing from the container (e.g. manual
  deletion): user receives a "file not found" response, not a server error.
- Deleting an attachment when the file is already gone from the container succeeds
  without error.
- Azure unreachable during delete: a single-attachment delete is refused with a
  message (nothing changes); deleting a test plan/case/run/execution/bug proceeds and
  leftover file paths are logged for operator cleanup.
- Credentials rotated or expired while running: failures are logged clearly; uploads
  resume once valid credentials are supplied.
- Operator switches back from Azure to local disk: files uploaded while on Azure are
  not automatically copied back (documented limitation).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST let an operator select Azure Blob Storage as the store for
  uploaded files through deployment configuration, without code changes.
- **FR-002**: System MUST keep local disk storage as the default when Azure is not
  configured, with no behaviour change for existing deployments.
- **FR-003**: System MUST store every uploaded file (web UI and API uploads, all
  object types that accept attachments, and images uploaded through the Markdown
  editor) in the configured Azure container when Azure storage is selected.
- **FR-004**: System MUST let the operator configure at minimum: storage account,
  container name, credentials, an optional path prefix within the container, and an
  optional endpoint URL (for the Azurite emulator, private endpoints, or sovereign
  clouds such as Azure Government / Azure China). When no endpoint is given, the
  standard public Azure endpoint for the account is used.
- **FR-004a**: The full feature (upload, download, delete, migration, configuration
  check) MUST be testable end to end against the Azurite emulator without a real
  Azure subscription.
- **FR-005**: System MUST authenticate to Azure using either (a) a storage account
  key / connection string, or (b) Azure managed identity (no stored secret), selected
  by configuration. SAS tokens and service principal secrets are out of scope for
  this version.
- **FR-006**: System MUST never write credentials or secret values to logs, error
  pages, or diagnostic output.
- **FR-007**: System MUST serve stored files only to users holding the "view
  attachment" permission, exactly as for local storage today.
- **FR-008**: Stored files MUST NOT be publicly readable from Azure without Kiwi TCMS
  authorization. When Azure is reachable at startup and the container is found to
  allow public access, System MUST refuse to start, naming the container (treated as
  a configuration error). The configuration check MUST also report it.
- **FR-009**: System MUST deliver stored files as inert content (download or plain
  text), never as content the browser would render or execute, with one exception:
  safe raster image types (PNG, JPEG, GIF, WebP) MUST display inline when embedded
  in rendered Markdown text. SVG and all other types are always inert. The browser
  MUST NOT be allowed to guess a different content type.
- **FR-009a**: System MUST deliver stored files to permitted users by streaming them
  through Kiwi TCMS after the permission check; it MUST NOT redirect users to, or
  otherwise expose, direct or time-limited Azure links.
- **FR-009b**: Downloads MUST be streamed in chunks so the whole file is never held in
  server memory; stored files up to 100 MB MUST download successfully. Upload size
  handling stays as in the existing upload paths: uploads above the stock web server
  request limit (10 MB) additionally require the operator to raise the web server and
  worker limits, which the operator documentation MUST describe.
- **FR-010**: System MUST show users and send in downloads the same file name local
  storage would (the uploaded name, or the uniquely suffixed name for duplicates per
  FR-011).
- **FR-011**: System MUST NOT overwrite an existing stored file when a new upload has
  the same name; each upload gets a unique stored name.
- **FR-012**: System MUST delete the stored file from Azure when an attachment is
  deleted, if the existing "delete attachments from storage" setting is enabled.
- **FR-012a**: When Azure is unreachable, deleting a single attachment MUST fail with a
  user-friendly message and leave both the attachment record and the file unchanged.
  Accepted exception: through the API, if Azure fails in the instant between the
  file-existence check and the file removal, the record is deleted and the file is
  left in the container; it MUST then be logged as a leftover per FR-012b.
- **FR-012b**: When Azure is unreachable, deleting a parent object (test plan, test
  case, test run, execution, bug) MUST still succeed; System MUST log each leftover
  file path at error level so the operator can remove it later.
- **FR-013**: System MUST enforce the existing maximum upload size before writing to
  Azure.
- **FR-014**: System MUST NOT create an attachment record when the file could not be
  stored, and MUST show the user a clear failure message.
- **FR-015**: System MUST provide an operator-run migration that copies existing
  locally stored files into the configured container, is safe to re-run, leaves the
  originals untouched, and reports copied/skipped/failed counts.
- **FR-016**: System MUST provide a configuration check that verifies credentials and
  container access and reports the failing setting.
- **FR-016a**: When Azure storage is selected, System MUST refuse to start if required
  settings are missing or malformed, naming the offending setting (without its value).
- **FR-016b**: When settings are valid but Azure is unreachable at startup, System MUST
  start, log an error, and fail uploads/downloads with a user-friendly message until
  Azure recovers. System MUST NOT fall back to local disk while Azure is selected.
- **FR-017**: System MUST be enabled through the deployment's own settings layer,
  without modifying the upstream Kiwi TCMS core, so upstream upgrades stay simple.
- **FR-018**: Only uploaded user files are in scope; static application assets (CSS,
  JavaScript, images shipped with the application) continue to be served as today.

### Key Entities

- **Storage configuration**: Operator-supplied settings selecting the storage
  location (local disk or Azure) and, for Azure, account, container, credential type
  (account key or managed identity), optional path prefix and optional endpoint URL.
  Lives with deployment configuration, never in the database.
- **Stored file**: The binary content of an upload, held in Azure under a unique path;
  linked one-to-one to an existing attachment record. Attributes: path, size,
  content, original display name.
- **Attachment record** (existing): Links a stored file to a test plan, test case,
  test run, execution or bug, with uploader and timestamp. Unchanged by this feature.
- **Migration report**: Result of the one-time migration: counts of files copied,
  skipped (already present) and failed, with failed file paths.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An operator can switch a fresh deployment to Azure storage by setting
  configuration values only, in under 15 minutes following the documentation.
- **SC-002**: 100% of files uploaded after the switch (web and API) are retrievable
  byte-identical by permitted users.
- **SC-003**: 0 files are readable by anonymous visitors or users lacking the view
  permission, verified by a security test covering direct container access and
  application links.
- **SC-004**: With the application and the storage account in the same Azure region,
  upload and download of a 5 MB file each complete in under 5 seconds, measured from
  the application host through the stock web server.
- **SC-004a**: Downloading a 100 MB file keeps the server's per-request memory growth
  under 10 MB, and 10 concurrent 100 MB downloads complete without errors.
- **SC-005**: Migration of an existing deployment moves 100% of existing attachments,
  and any later run (before or after switching to Azure) reports 0 copied and 0
  failed.
- **SC-006**: Deployments that do not enable Azure pass the full existing test suite
  unchanged.
- **SC-007**: Misconfiguration (bad credentials, missing container) is reported with
  the failing setting named in 100% of tested cases, with no secret values shown.

## Assumptions

- Target users are operators of self-hosted Kiwi TCMS (often on Azure) plus the
  testers who upload and view attachments; testers see no UI change.
- The operator provisions the Azure storage account and private container in advance;
  the application does not create accounts.
- The existing maximum upload size (5 MB default) and the "view attachment"
  permission model are reused unchanged.
- Only user-uploaded files move to Azure; static assets, database, and backups are
  out of scope.
- Streaming downloads through the application adds app-server bandwidth and occupies
  an application worker per download (previously the web server served files
  directly); acceptable given the 5 MB default upload cap and the web server's
  response buffering. Operators expecting many large downloads size workers
  accordingly.
- When managed identity is used, the operator grants the identity read/write/delete
  access to the container in Azure beforehand.
- A single container per deployment; multi-container or per-product routing is out
  of scope.
- Automatic copy-back from Azure to local disk when switching back is out of scope.
- Encryption at rest is provided by Azure's default storage encryption; customer
  managed keys are an Azure-side configuration outside this feature.
- This feature is independent of, but should follow the same configuration pattern as,
  the planned Cloudflare R2 storage feature (`001-cloudflare-r2-storage`), so both
  cloud options feel consistent to operators.
- Existing-file migration is in scope (User Story 3) because most real adopters are
  existing installations.
