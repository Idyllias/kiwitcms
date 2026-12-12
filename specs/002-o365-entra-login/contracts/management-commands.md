# Contract: Management Commands

These commands work in every `LUMIN8_AUTH_MODE`, including `off`, so they can be used
before the switch (FR-016b). In Azure, run them with
`az containerapp exec -n <app> -g <rg> --command "/Kiwi/manage.py <cmd> …"`, where the
managed identity is available for Graph.

## `lumin8_bulk_invite` (FR-016a)

```text
manage.py lumin8_bulk_invite [--list] [--exclude USERNAME ...] [--dry-run] [--yes]
                             [--actor USERNAME]
```

- `--list`: print eligible accounts (username, email, groups) and not-invitable accounts
  with their reason, then exit 0.
- Without `--list`: show the same table, then ask for confirmation unless `--yes` is
  given. Send one invitation per eligible account, linked to that account
  (`existing_user`), keeping the account's current groups.
- `--dry-run`: resolve each address against the directory (member or guest) without
  sending or writing anything.
- `--actor`: the username recorded as `invited_by`. If it is left out, `invited_by` is
  null and the audit log records `actor=cli`.
- Output summary: `sent=N skipped=N failed=N`, followed by one line per skipped or failed
  account with its reason.
- Exit codes: `0` when all were sent or skipped, `1` when any failed, `2` on usage or
  configuration error. The Graph identity being unavailable counts as a configuration
  error, and the message names the missing role.
- Idempotent: a re-run skips accounts that already have a pending or accepted
  invitation, or are linked.

## `lumin8_service_account` (FR-025a; scripting and recovery)

```text
manage.py lumin8_service_account create NAME [--group G ...] [--expires YYYY-MM-DD|never]
                                            [--description TEXT]
manage.py lumin8_service_account rotate NAME [--expires YYYY-MM-DD|never]
manage.py lumin8_service_account disable|enable|delete NAME
manage.py lumin8_service_account list
```

- `create` and `rotate` print the generated password once, on stdout, on a line of its
  own. Nothing else goes to stdout, so it can be piped into a CI secret store.
- The `Administrator` group is refused, and so is a name that clashes with an existing
  user (exit 2).

## `lumin8_grant_admin` (recovery; FR-011 escape hatch)

```text
manage.py lumin8_grant_admin --oid GUID [--username NAME]
```

Links the directory identity (in the configured tenant) to `NAME`, or creates the
account, and makes it a superuser. Use it when every administrator has lost access.
Logged as `event=bootstrap_admin_linked actor=cli`.

## `lumin8_expire_invitations`

Marks pending invitations past `expires_at` as expired, logs `invite_expired` for each,
and prints the count. It is optional (expiry is also applied lazily). It suits a
scheduled Container Apps job.

## `lumin8_check_auth`

Diagnostic. Prints one line per check, each `OK` or `FAIL <reason>`:

1. the mode and the configuration are valid;
2. the probe is `on`;
3. a Graph token can be obtained;
4. the Graph roles `User.Invite.All` and `User.ReadBasic.All` are present in the token;
5. a directory lookup of the bootstrap OID succeeds;
6. at least one active administrator exists.

Exit code is 0 only when every check is OK. In `off` mode, checks 3–5 still run.
