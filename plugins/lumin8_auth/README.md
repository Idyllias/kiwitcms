# lumin8_auth

Microsoft 365 (Entra ID) sign-in for Kiwi TCMS, invite-only, with no secret in the app.
Design: `specs/002-o365-entra-login/` (spec, plan, research R1–R16, contracts, quickstart).

Azure Container Apps built-in authentication ("Easy Auth") signs people in. The app trusts
the `X-MS-CLIENT-PRINCIPAL*` headers only after probing `/.auth/login/aad`, links people by
Entra object id, and lets in only people an administrator invited.

Needs PostgreSQL or SQLite: the pending-invitation uniqueness rules are conditional
constraints, which MySQL and MariaDB ignore.

## Modes (`LUMIN8_AUTH_MODE`)

| Mode | Effect |
|------|--------|
| unset / `off` | Stock Kiwi password login. Only the models and the management commands exist. |
| `entra` | Platform sign-in. Passwords are accepted only for service accounts, only on the API. |
| `dev` | Every web request is the fake user `LUMIN8_DEV_USER_EMAIL`. Refused in a production build. |

All variables, defaults and refusal messages: `specs/002-o365-entra-login/contracts/configuration.md`.

## Local development (no Azure)

```bash
uv pip install -e plugins
LUMIN8_AUTH_MODE=dev LUMIN8_DEV_USER_EMAIL=dev@example.test LUMIN8_DEV_USER_GROUPS=superuser \
  ./manage.py runserver --settings=lumin8_auth.settings_devel
```

`LUMIN8_DEV_USER_GROUPS` takes existing group names, or `superuser`.

## Tests

```bash
./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings
```

Upstream tests run unchanged with the mode unset (`make test`).

## Setting up an Azure environment

`plugins/lumin8_deploy/entra-auth-setup.sh` (needs Owner on the resource group and a
directory role of Global Administrator or Privileged Role Administrator):

1. `--stage prepare`: app registration (no secret), managed identity, Graph roles. The app
   stays in password mode.
2. Create a service account for each CI pipeline (below), then move the pipeline to it.
3. `manage.py lumin8_bulk_invite --list`, then `--yes`: invites existing accounts.
4. `--stage switch`: turns on Easy Auth, sets the app settings, runs `lumin8_check_auth`.
5. The bootstrap administrator signs in; `lumin8_check_auth` should print six OK lines.

## Service accounts for automation

People cannot use passwords on `/json-rpc/` or `/xml-rpc/`. Create one account per pipeline
under Access → Service accounts, or `manage.py lumin8_service_account create NAME --group Tester`
(the password is printed once on stdout). Passwords expire after a year by default and
can be rotated. `tcms-api` works unchanged.

## Known limits

- A stock `UserField` (manager, assignee, CC…) still accepts the exact username of a removed
  (inactive) account (research R6).
- A service account can change its own password through the stock `User.update` RPC, which
  does not reset the overlay's expiry clock (research R7).
- The "Access" menu item sits under MORE and is visible to everyone; non-administrators get 403.
- The last-administrator rule covers the overlay's own pages and commands. Stock admin pages
  and `User.deactivate` keep upstream's last-superuser guard, so an administrator who holds
  rights only through the `Administrator` group can still be removed there. Recover with
  `manage.py lumin8_grant_admin`. A stock deactivation also clears the superuser and staff
  flags, which an overlay restore does not bring back (research R16).
- Upstream's `modernrpc.core` logger writes RPC call parameters at DEBUG level, which
  includes the password of `Auth.login`. Never enable DEBUG logging for it in production.
- The "Access" pages use plain function views behind `admin_required` rather than class views
  with permission codenames, because the rule is "superuser or `Administrator` group".

## Removing the overlay (research R14)

1. Set `LUMIN8_AUTH_MODE=off`, or drop `tcms_settings_dir/lumin8_auth.py`.
2. Disable Easy Auth: `entra-auth-setup.sh --disable`.
3. Give people passwords where needed: `./manage.py changepassword USER`.
4. Optionally `./manage.py migrate lumin8_auth zero`, then uninstall the package.
