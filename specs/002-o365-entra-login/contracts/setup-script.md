# Contract: Environment Setup Script (FR-024, Story 6)

**File**: `plugins/lumin8_deploy/entra-auth-setup.sh`. This is a Bash script that uses
the `az` CLI. It is not a Python package, and the `lumin8_` prefix follows Principle I.

```text
entra-auth-setup.sh --resource-group RG --app CONTAINER_APP
                    --bootstrap-admin UPN_OR_EMAIL
                    [--tenant TENANT_ID] [--app-name REGISTRATION_NAME]
                    [--public-url https://HOST] [--api-paths /json-rpc/,/xml-rpc/]
                    [--stage prepare|switch|all] [--disable] [--yes]
```

- `--stage prepare`: steps 1–4 only. It grants Graph access so that bulk invite can run
  before the switch (FR-016b). The app stays in password mode.
- `--stage switch`: preflight, then steps 5–7. This flips sign-in to Microsoft (the
  clean switch) and verifies it.
- `--public-url`: the canonical origin when a custom domain is used (default
  `https://<container app fqdn>`).
- `--api-paths`: the API path prefixes (default `/json-rpc/,/xml-rpc/`). The script uses
  this one value for both the Easy Auth excluded paths (step 5) and
  `LUMIN8_AUTH_API_PATHS` (step 6), so the two cannot drift apart.
- `--stage all` (default): every step.
- `--disable`: turns Easy Auth off and sets `LUMIN8_AUTH_MODE=off` (research R14).

## Steps (each idempotent: look up first, create or update only when different)

1. **Preflight** (Story 6 #3). Check that `az` is signed in and get the tenant. Check that
   the caller has `Owner` on the Container App's resource group or subscription. Check
   that the caller holds the `Global Administrator` or `Privileged Role Administrator`
   directory role (needed to grant Graph application roles). Stop at the first missing
   right, naming it.
2. **App registration**. Find it by display name (default `kiwitcms-<app>`); create it if
   it is missing. Then set:
   - sign-in audience `AzureADMyOrg`;
   - web redirect URI `https://<fqdn>/.auth/login/aad/callback`;
   - ID-token issuance enabled.

   Ensure that a service principal exists. **No client secret is created** (research R3).
3. **Managed identity**. `az containerapp identity assign --system-assigned`. This does
   nothing if the identity is already assigned.
4. **Graph application roles**. Read the Microsoft Graph service principal's `appRoles`
   for `User.Invite.All` and `User.ReadBasic.All`. For each role the identity does not
   already hold, `POST /servicePrincipals/{mi}/appRoleAssignments`.
5. **Easy Auth**. Configure the Microsoft provider: client ID, issuer
   `https://login.microsoftonline.com/<tid>/v2.0`, no secret. Turn on platform auth, set
   `RedirectToLoginPage`, require HTTPS, and set the excluded paths (each `--api-paths`
   entry plus `/lumin8_auth/signed-out/`), as in [configuration.md](configuration.md).
6. **App settings**. Resolve the bootstrap admin's object id with
   `az ad user show --id <UPN>`; a guest is found by `mail`. Then set the env vars
   `LUMIN8_AUTH_MODE=entra`, `LUMIN8_ENTRA_TENANT_ID`, `LUMIN8_AUTH_PUBLIC_URL=https://<fqdn>`
   (or `--public-url` for a custom domain), `LUMIN8_AUTH_API_PATHS` (from `--api-paths`)
   and `LUMIN8_BOOTSTRAP_ADMIN_OID`. This creates
   a new revision.
7. **Verify**. Run `lumin8_check_auth` through `az containerapp exec` and print its
   output. A failure makes the script exit non-zero.

## Output and guarantees

- The script never prints or stores a secret. No secret is created (SC-007).
- Before every write it prints what it would change. With no `--yes` it asks once for
  confirmation.
- A re-run on a configured environment reports `unchanged` for each step and creates
  nothing (Story 6 #2).
- Exit codes: `0` success, `1` a step failed (the failing step is named), `2` a
  preflight right is missing or usage is wrong.
