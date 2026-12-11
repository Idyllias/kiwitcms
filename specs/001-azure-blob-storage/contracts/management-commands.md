# Contract: Management Commands

Available when Azure variables are present (overlay app loaded), whether or not
`KIWI_FILE_STORAGE=azure`.

## `manage.py check_azure_storage`

Verifies configuration and access (FR-016, SC-007). Never prints secret values.

Steps, stop at first failure:

1. Configuration parsed (already guaranteed at startup).
2. Credential obtains access (managed identity token or account key) → else `AUTH`.
3. Container exists → else `CONTAINER`.
4. Container has no public access → else `PUBLIC_ACCESS` (same condition makes the
   app refuse to start, FR-008; run this command with
   `KIWI_AZURE_STORAGE_STARTUP_PROBE=false` to diagnose it).
5. Write, read back, compare, delete probe blob `<prefix>.lumin8-healthcheck/<uuid>`
   → else `PERMISSION` (names missing operation: write/read/delete).

Output (stdout), one line per step: `OK   <step>` / `FAIL <step>: <reason naming
setting>`. Exit code `0` all OK, `2` any failure.

## `manage.py migrate_uploads_to_azure [--source DIR] [--dry-run] [--verbosity N]`

Copies existing local files to Azure (FR-015, SC-005).

| Option | Default | Meaning |
|--------|---------|---------|
| `--source` | `settings.MEDIA_ROOT` | Local uploads root. Read-only. |
| `--dry-run` | off | Report what would be copied; write nothing. |

Behaviour: for each `Attachment` row ordered by `id`: source file
`<source>/<attachment_file.name>`; target blob `prefix + name`.

| Situation | Action | Counted as |
|-----------|--------|------------|
| source missing, blob exists | none | skipped (`azure-only`: uploaded after the switch or local copy removed) |
| source missing, blob missing | none | failed `missing-source` |
| blob exists, same size and MD5 as source | none | skipped |
| otherwise | upload (`overwrite=True`, MD5 set), then verify size + MD5 | copied, or failed `upload-error` / `verify-mismatch` |

Output: progress every 100 rows at verbosity ≥ 1; final summary
`copied=<n> skipped=<n> failed=<n>` then one `FAILED <id> <name> <reason>` line each.
Exit code `0` if failed = 0, else `1`. Source files are never modified or deleted.
Safe to interrupt and re-run, before or after switching to Azure (post-switch runs
report Azure-only uploads as skipped, so a clean re-run is always `failed=0`).
