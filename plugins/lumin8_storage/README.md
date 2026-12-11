# lumin8_storage: Azure Blob Storage for Kiwi TCMS uploads

Overlay Django app that stores uploaded files (attachments, Markdown editor images,
RPC uploads) in a **private** Azure Blob Storage container instead of local disk.
Nothing under `tcms/` is modified. With no `KIWI_AZURE_STORAGE_*` variables set,
Kiwi TCMS behaves exactly as stock.

Downloads always go through Kiwi TCMS at `/uploads/...`, so the same
`attachments.view_attachment` permission check applies. Users never receive an
Azure URL.

## Install

```bash
docker build -f plugins/lumin8_kiwitcms.Dockerfile -t tcms .
```

This image is the stock image plus everything in `plugins/` (installed with pip from
`plugins/pyproject.toml`: the `lumin8_storage` package, `azure-storage-blob` and
`azure-identity`) and `plugins/tcms_settings_dir/lumin8_azure_storage.py`, copied into
the stock `tcms_settings_dir` package. Locally, `tcms.settings.devel` does not read
`tcms_settings_dir/`; use `--settings=lumin8_storage.settings_devel` instead.

## Configuration

| Variable | Default | Meaning |
|----------|---------|---------|
| `KIWI_FILE_STORAGE` | `local` | `local` or `azure`. Anything else refuses to start. |
| `KIWI_AZURE_STORAGE_AUTH` | `account_key` | `account_key` or `managed_identity` |
| `KIWI_AZURE_STORAGE_ACCOUNT_NAME` | | Storage account name (not needed with a connection string) |
| `KIWI_AZURE_STORAGE_ACCOUNT_KEY` | | **Secret.** Account key, or the path to a file that holds it (Docker secrets) |
| `KIWI_AZURE_STORAGE_CONNECTION_STRING` | | **Secret.** Alternative to name + key (`account_key` auth only) |
| `KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID` | | User-assigned identity; omit for system-assigned |
| `KIWI_AZURE_STORAGE_CONTAINER` | | **Required.** Existing private container |
| `KIWI_AZURE_STORAGE_PREFIX` | `""` | Optional folder inside the container |
| `KIWI_AZURE_STORAGE_ENDPOINT` | `https://<account>.blob.core.windows.net` | Private endpoint, sovereign cloud or Azurite URL |
| `KIWI_AZURE_STORAGE_ALLOW_HTTP` | `false` | Allow `http://` endpoints on non-loopback hosts (Azurite in Docker only) |
| `KIWI_AZURE_STORAGE_AUDIENCE` | SDK default | Token audience for managed identity in sovereign clouds |
| `KIWI_AZURE_STORAGE_CONNECT_TIMEOUT` | `5` | Seconds |
| `KIWI_AZURE_STORAGE_READ_TIMEOUT` | `20` | Seconds |
| `KIWI_AZURE_STORAGE_STARTUP_PROBE` | `true` | Check the container at startup (see below) |

When the Azure variables are set but `KIWI_FILE_STORAGE=local`, only the management
commands are enabled. Use this to run the migration before switching.

Invalid or missing settings stop Kiwi TCMS at startup with a message that names
the variable but never shows its value.

### Managed identity

Give the identity (App Service, VM, AKS workload identity) the
**Storage Blob Data Contributor** role on the container or the account. On AKS
with workload identity (`AZURE_FEDERATED_TOKEN_FILE` set), the workload identity
credential is used automatically.

### Private container (required)

The container must not allow anonymous access. When the startup probe finds a
public container, Kiwi TCMS **refuses to start**:

```text
ImproperlyConfigured: KIWI_AZURE_STORAGE_CONTAINER kiwi-uploads allows public access; make it private
```

To diagnose it, start once with `KIWI_AZURE_STORAGE_STARTUP_PROBE=false` and run
`check_azure_storage`. Use the probe switch **only for diagnosis**: while it is off,
nothing verifies that the container is private.

When Azure cannot be reached at startup, Kiwi TCMS logs an error and starts anyway.
Uploads and downloads show "File storage is temporarily unavailable. Please try again
later." until Azure is back.

### Credentials rotation

Keys and connection strings are read once at startup. After you rotate a key,
**restart** Kiwi TCMS with the new value. Managed identity tokens refresh on their own.

## Commands

```bash
./manage.py check_azure_storage
```

Checks the credential, the container, private access, and write/read/delete
permission with a temporary probe blob (`<prefix>.lumin8-healthcheck/<uuid>`).
Prints `OK   <step>` or `FAIL <step>: <reason>`. Exit code `0` when everything
passes, `2` on any failure. It never prints secrets.

```bash
./manage.py migrate_uploads_to_azure [--source /Kiwi/uploads] [--dry-run]
```

Copies every existing attachment from local disk to the container, keeping the same
names. Prints `copied=N skipped=N failed=N` followed by one `FAILED <id> <name>
<reason>` line per failure. Exit code `0` when nothing failed, `1` otherwise.
Local files are never changed. The command is safe to interrupt and re-run.

## Moving an existing installation

1. Set the `KIWI_AZURE_STORAGE_*` variables and keep `KIWI_FILE_STORAGE=local`.
2. `./manage.py check_azure_storage`
3. `./manage.py migrate_uploads_to_azure`. Re-run it until `failed=0`.
4. Set `KIWI_FILE_STORAGE=azure` and restart.
5. Run `migrate_uploads_to_azure` once more to pick up files uploaded during the
   switch. Files already in Azure count as `skipped` (`azure-only`).
6. Download a few old and new attachments to verify.
7. Keep the old uploads volume until you are confident, then remove it.

## Rollback

Set `KIWI_FILE_STORAGE=local` (or remove the variables) and restart. Files uploaded
while Azure was active stay in Azure and are **not** copied back. Their attachments
return 404 under local storage until you download them from the container into the
uploads volume with the same names, for example with `az storage blob download-batch`.

## Deletes during an outage

* Deleting a single attachment in the UI is refused. The attachment is kept and the
  user sees the "temporarily unavailable" message.
* Deleting a parent object (test plan, test case, test run, execution, bug) still
  succeeds. Blobs that could not be removed are logged on the logger
  `lumin8_storage.leftover` at ERROR:

  ```text
  leftover blob: attachments/testcases_testcase/42/log.txt (storage unavailable)
  ```

  Delete those blobs by hand (or with a lifecycle rule) once Azure is back.
* RPC `Attachment.remove_attachment`: when Azure fails after the existence check,
  upstream deletes the row anyway. The blob is logged as leftover in the same way.

To make the parent delete tolerant, the overlay swaps upstream's
`tcms.signals.handle_attachments_pre_delete` receiver for a wrapper that calls it.
This uses Django's public `Signal.disconnect`/`connect` API.

## Not supported

* `Attachment.attach_to(new_object, update_path=True)` needs a local file path.
  Azure blobs have no local path, so it raises `NotImplementedError`. Kiwi TCMS
  itself does not call it with `update_path=True`.
* SAS tokens and service principal secrets.

## Web server limits

The overlay leaves the stock nginx and uWSGI configuration unchanged:

* nginx `client_max_body_size 10m` caps request bodies, so the largest upload is
  10 MB, or about 7 MB through RPC because of base64. Kiwi TCMS also enforces
  `FILE_UPLOAD_MAX_SIZE`, which defaults to 5 MB.
* uWSGI `harakiri = 30` kills any request that runs longer than 30 seconds. A large
  download on a slow client can hit this.
* Each download occupies one uWSGI worker for as long as the file streams from
  Azure. Size `processes` for the number of concurrent downloads you expect.

To allow larger files, mount edited copies of both files and raise
`FILE_UPLOAD_MAX_SIZE` in a file under `tcms_settings_dir/`:

```yaml
services:
  web:
    image: tcms
    volumes:
      # copy of etc/nginx.conf with:  client_max_body_size 110m;
      - ./overrides/nginx.conf:/Kiwi/etc/nginx.conf:ro
      # copy of etc/uwsgi.conf with:  harakiri = 300
      - ./overrides/uwsgi.conf:/Kiwi/etc/uwsgi.conf:ro
      # contains: FILE_UPLOAD_MAX_SIZE = 104857600
      - ./overrides/upload_size.py:/venv/lib64/python3.14/site-packages/tcms_settings_dir/upload_size.py:ro
    environment:
      KIWI_FILE_STORAGE: azure
      KIWI_AZURE_STORAGE_AUTH: managed_identity
      KIWI_AZURE_STORAGE_ACCOUNT_NAME: kiwiprod
      KIWI_AZURE_STORAGE_CONTAINER: kiwi-uploads
```

Check the image's site-packages path with
`docker run --rm tcms /venv/bin/python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])"`.

## Development

See `specs/001-azure-blob-storage/quickstart.md`. Install the overlays into your
virtualenv once, from the repository root:

```bash
pip install -e plugins
```

Then run the tests with:

```bash
./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings
# against Azurite as well:
LUMIN8_AZURITE_URL=http://127.0.0.1:10000/devstoreaccount1 \
    ./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings
```

## Removing the overlay

Unset the variables and restart (or delete `plugins/tcms_settings_dir/lumin8_azure_storage.py`
and rebuild the image).
There are no models and no migrations to undo.
