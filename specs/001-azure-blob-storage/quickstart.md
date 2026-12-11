# Quickstart: Azure Blob Storage for Uploaded Files

How to run, try, and verify the feature. Commands assume repo root.

## 1. Local development with Azurite

```bash
docker run -d --name azurite -p 10000:10000 \
    mcr.microsoft.com/azure-storage/azurite \
    azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck --loose

pip install -r requirements/base.txt -r requirements/devel.txt
pip install -e plugins     # every lumin8_* overlay + its pinned Azure SDKs

# upstream settings derive LANGUAGE_CODE from LANG; "C" breaks startup
export LANG=en_US.UTF-8

# Azurite well-known dev account
export KIWI_FILE_STORAGE=azure
export KIWI_AZURE_STORAGE_ACCOUNT_NAME=devstoreaccount1
export KIWI_AZURE_STORAGE_ACCOUNT_KEY='Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=='
export KIWI_AZURE_STORAGE_ENDPOINT=http://127.0.0.1:10000/devstoreaccount1
export KIWI_AZURE_STORAGE_CONTAINER=kiwi-uploads

# create the private container once
python -c "from azure.storage.blob import BlobServiceClient as C; import os; \
C(os.environ['KIWI_AZURE_STORAGE_ENDPOINT'], credential={'account_name': os.environ['KIWI_AZURE_STORAGE_ACCOUNT_NAME'], 'account_key': os.environ['KIWI_AZURE_STORAGE_ACCOUNT_KEY']}).create_container(os.environ['KIWI_AZURE_STORAGE_CONTAINER'])"

# tcms.settings.devel does not scan tcms_settings_dir/, so use the overlay's
# devel settings (devel + lumin8_storage.conf.apply)
export DJANGO_SETTINGS_MODULE=lumin8_storage.settings_devel
./manage.py migrate
./manage.py check_azure_storage          # expect all OK, exit 0
./manage.py runserver
```

## 2. Verify user stories

| Story | Steps | Expected |
|-------|-------|----------|
| US1 | Attach file to a test case in UI; `TestCase.add_attachment` via RPC; paste PNG in Markdown editor | Blobs appear under `attachments/...` in container; nothing new under `uploads/`; files download byte-identical; PNG renders inline |
| US2 | Open `/uploads/<name>` as anonymous, as user without `view_attachment`, as permitted user; upload `.svg`/`.html` (without script tags) and open | 403, 403, 200; SVG/HTML served `text/plain`, never rendered; no Azure URL in page source or RPC output; making the container public then restarting → refuses to start naming the container |
| US3 | With `KIWI_FILE_STORAGE=local` and Azure vars set: `./manage.py migrate_uploads_to_azure`; run again; switch to `azure`, upload a new file, run once more | First run copied=N failed=0; second run copied=0 skipped=N; post-switch run copied=0 failed=0 (new upload counted as skipped); all old attachments download |
| US4 | Unset container var → start; stop Azurite → start, upload, delete attachment, delete a test case | Refuses to start naming `KIWI_AZURE_STORAGE_CONTAINER`; starts with ERROR log; upload shows friendly error and no row; attachment delete refused, row kept; test case deleted, leftover blob paths logged |

## 3. Automated tests

```bash
# overlay unit tests (no Azure needed)
./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings

# + integration tests against Azurite
LUMIN8_AZURITE_URL=http://127.0.0.1:10000/devstoreaccount1 \
    ./manage.py test lumin8_storage --settings=lumin8_storage.tests.settings

# upstream suite must stay green, Azure off (SC-006);
# needs `npm install` in tcms/ first, otherwise page tests fail on missing static files
make test
```

Lint (from repo root):

```bash
black --check plugins
isort --check-only --src . --src plugins plugins
flake8 plugins
PYTHONPATH=.:./tcms/ DJANGO_SETTINGS_MODULE=lumin8_storage.tests.settings \
    pylint --load-plugins=pylint_django --load-plugins=kiwi_lint \
    --load-plugins=pylint.extensions.docparams --load-plugins=pylint.extensions.no_self_use \
    -d missing-docstring -d duplicate-code -d module-in-directory-without-init \
    -d similar-string plugins/lumin8_storage plugins/tcms_settings_dir/lumin8_azure_storage.py
```

## 4. Production (Docker)

```bash
docker build -f plugins/lumin8_kiwitcms.Dockerfile -t tcms .
```

Set the variables from `contracts/configuration.md` on the `web` service (secrets may
point at files, e.g. `KIWI_AZURE_STORAGE_ACCOUNT_KEY=/run/secrets/azure-key`). For
managed identity: `KIWI_AZURE_STORAGE_AUTH=managed_identity`, grant the identity
**Storage Blob Data Contributor** on the container, omit the key. The `uploads`
volume can be removed after migration is verified.

Operator details (web server upload limits, public-container refusal, credential
rotation, leftover-blob log) are in `plugins/lumin8_storage/README.md`.

## 5. Roll back

Set `KIWI_FILE_STORAGE=local` (or remove all `KIWI_AZURE_STORAGE_*` vars) and restart.
Stock behaviour returns. Files uploaded while on Azure stay in Azure (not copied back).
