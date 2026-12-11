# Contract: Deployment Configuration

Read once at settings load by `lumin8_storage.conf.apply()`, invoked from
`plugins/tcms_settings_dir/lumin8_azure_storage.py`. Variables marked *secret* are resolved with
`tcms.utils.secrets.get_secret`: the value may be the secret itself or an absolute
path to a file containing it (Docker secrets).

| Variable | Default | Secret | Meaning |
|----------|---------|--------|---------|
| `KIWI_FILE_STORAGE` | `local` | | `local` or `azure`. Anything else → refuse to start. |
| `KIWI_AZURE_STORAGE_AUTH` | `account_key` | | `account_key` or `managed_identity`. |
| `KIWI_AZURE_STORAGE_ACCOUNT_NAME` | — | | Storage account name. Required unless connection string given. |
| `KIWI_AZURE_STORAGE_ACCOUNT_KEY` | — | yes | Required for `account_key` auth unless connection string given. |
| `KIWI_AZURE_STORAGE_CONNECTION_STRING` | — | yes | Alternative to name + key (`account_key` auth only). Its `BlobEndpoint` / `BlobSecondaryEndpoint` follow the same https rule as `ENDPOINT`; without `BlobEndpoint`, `DefaultEndpointsProtocol=http` needs `ALLOW_HTTP=true`. Cannot be combined with `ENDPOINT`. |
| `KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID` | — | | User-assigned identity client ID; omit for system-assigned. |
| `KIWI_AZURE_STORAGE_CONTAINER` | — | | Required. Existing private container. |
| `KIWI_AZURE_STORAGE_PREFIX` | `""` | | Optional path prefix inside the container. |
| `KIWI_AZURE_STORAGE_ENDPOINT` | `https://<account>.blob.core.windows.net` | | Full blob service URL (Azurite, private endpoint, sovereign cloud). Not with `CONNECTION_STRING` (use its `BlobEndpoint=`). |
| `KIWI_AZURE_STORAGE_ALLOW_HTTP` | `false` | | Permit `http://` endpoint on non-loopback host (Azurite in Docker). |
| `KIWI_AZURE_STORAGE_AUDIENCE` | SDK default | | Token audience for managed identity in sovereign clouds. |
| `KIWI_AZURE_STORAGE_CONNECT_TIMEOUT` | `5` | | Seconds. |
| `KIWI_AZURE_STORAGE_READ_TIMEOUT` | `20` | | Seconds. |
| `KIWI_AZURE_STORAGE_STARTUP_PROBE` | `true` | | Probe container at startup: outage → log error and continue; public container → refuse to start. |

## Activation rules

| Azure variables present? | `KIWI_FILE_STORAGE` | Effect |
|--------------------------|---------------------|--------|
| no | `local` / unset | No change at all (FR-002). Overlay not loaded. |
| yes | `local` / unset | Overlay app loaded (commands: check, migration). Storage stays local. Variables are fully validated: an incomplete set refuses to start with `"... is required when any KIWI_AZURE_STORAGE_* variable is set, even with KIWI_FILE_STORAGE=local (found: <variable names>)"`. |
| yes | `azure` | Overlay app + middleware loaded; `STORAGES["default"]` → `lumin8_storage.storage.AzureBlobStorage`; `ROOT_URLCONF` → `lumin8_storage.urls`. |
| no / incomplete | `azure` | Refuse to start: `ImproperlyConfigured("KIWI_AZURE_STORAGE_CONTAINER is required when KIWI_FILE_STORAGE=azure")`. |

## Error message contract (FR-006, FR-016a)

- Names the variable, never echoes its value.
- Format: `ImproperlyConfigured("<VARIABLE> <problem>")`, e.g.
  `"KIWI_AZURE_STORAGE_ENDPOINT must use https:// (set KIWI_AZURE_STORAGE_ALLOW_HTTP=true for emulators)"`.
- Validation matrix in `data-model.md` → StorageConfig.

## Settings written into Django scope (when active)

```python
STORAGES["default"] = {"BACKEND": "lumin8_storage.storage.AzureBlobStorage"}
INSTALLED_APPS += ["lumin8_storage"]
MIDDLEWARE += ["lumin8_storage.middleware.StorageUnavailableMiddleware"]
ROOT_URLCONF = "lumin8_storage.urls"
LUMIN8_AZURE_STORAGE = StorageConfig(...)
```

`MEDIA_URL`, `FILE_UPLOAD_MAX_SIZE`, `DELETE_ATTACHMENTS_FROM_DISK`, nginx config:
unchanged.
