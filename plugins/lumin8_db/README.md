# lumin8_db: PostgreSQL sign-in with a Microsoft Entra token

Azure Database for PostgreSQL flexible servers with **password authentication
turned off** accept only an Entra access token as the password. A token lasts
about an hour, so Kiwi's static `KIWI_DB_PASSWORD` cannot work. This overlay adds
a Django database backend (`lumin8_db.postgresql`) that gets a fresh token from
the app's managed identity each time Django opens a connection.

Nothing under `tcms/` changes. `plugins/tcms_settings_dir/lumin8_db.py` points
`DATABASES["default"]` at the backend when you ask for it. With
`LUMIN8_DB_AUTH` unset (or `password`) the image behaves like stock.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `LUMIN8_DB_AUTH` | `password` | `password` (stock), `managed_identity` (Container Apps, VMs, AKS workload identity) or `default` (`DefaultAzureCredential`: `az login` on a developer machine) |
| `LUMIN8_DB_MANAGED_IDENTITY_CLIENT_ID` | | Client id of the app's user-assigned identity (required when the app has one, as the OfficeTools apps do). Leave empty only for a system-assigned identity |
| `KIWI_DB_ENGINE` | | Must be `django.db.backends.postgresql` |
| `KIWI_DB_HOST` | | For example `office-tools-prd-pg.postgres.database.azure.com` |
| `KIWI_DB_NAME` | | Database name |
| `KIWI_DB_USER` | | The **Entra principal name** that is a database role (the managed identity's name). Required; the stock default `kiwi` is refused |
| `KIWI_DB_PASSWORD` | | Ignored in Entra mode |

`sslmode=require` is set unless you set another one. Startup fails with a clear
message if the engine is not PostgreSQL or `KIWI_DB_USER` is missing.

## One-time database setup

The server needs Entra authentication enabled and the identity registered as a
database role. As an Entra administrator of the server:

```sql
-- in the "postgres" database
SELECT * FROM pgaadauth_create_principal('<managed identity name>', false, false);
```

then, in the Kiwi database, as that administrator:

```sql
CREATE DATABASE kiwi;                         -- if it does not exist
GRANT ALL PRIVILEGES ON DATABASE kiwi TO "<managed identity name>";
\c kiwi
GRANT ALL ON SCHEMA public TO "<managed identity name>";
```

The role must be able to create tables: Kiwi runs its own migrations.

## Behaviour

- Tokens are cached per process and renewed 5 minutes before they expire.
- A failure to get a token raises Django's `OperationalError` with the Azure error
  type and message. The token is never logged.
- `OPTIONS["pool"]` is refused: a pool would keep connections opened with an
  expired token. Use Django's `CONN_MAX_AGE` instead (an open connection keeps
  working after its token expires; only new connections need a fresh one).

## Not verified here

The unit tests use fake credentials and never contact Azure or PostgreSQL. The
real token exchange and the `pgaadauth_create_principal` steps have not been run.

## Tests

```bash
LANG=en_US.UTF-8 .venv/bin/python manage.py test lumin8_db --settings=lumin8_db.tests.settings
```

They need `psycopg` installed (`requirements/postgres.txt`).
