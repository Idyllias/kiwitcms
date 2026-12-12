# Quickstart: Microsoft 365 (Entra ID) Sign-In

How to run, try and verify the feature. Commands assume the repo root.

## 1. Local development (dev mode, no Microsoft sign-in)

```bash
pip install -r requirements/base.txt -r requirements/devel.txt
pip install -e plugins            # every lumin8_* overlay
export LANG=en_US.UTF-8

export LUMIN8_AUTH_MODE=dev
export LUMIN8_DEV_USER_EMAIL=dev.admin@example.test
export LUMIN8_DEV_USER_GROUPS=superuser          # or: Tester  /  Tester,Administrator

# tcms.settings.devel does not scan tcms_settings_dir/, so use the overlay's devel
# settings (devel + lumin8_storage.conf.apply if installed + lumin8_auth.conf.apply)
export DJANGO_SETTINGS_MODULE=lumin8_auth.settings_devel
# Graph is faked in dev unless you have `az login` and want the real directory:
export LUMIN8_GRAPH_CLIENT=lumin8_auth.tests.fakes.FakeGraphClient
# sending invitations (even to the fake directory) also needs these two; any GUID and
# any https origin will do in dev
export LUMIN8_ENTRA_TENANT_ID=00000000-0000-4000-8000-000000000001
export LUMIN8_AUTH_PUBLIC_URL=https://kiwi.example.test
./manage.py migrate
./manage.py runserver
```

Every page opens signed in as `dev.admin@example.test` (Story 5 #1). To try Story 5 #2,
run with `DJANGO_SETTINGS_MODULE=tcms.settings.product` (where `DEBUG=False`), or with
`LUMIN8_PRODUCTION_BUILD=1`. Startup is refused with
`LUMIN8_AUTH_MODE=dev is not allowed in a production build`.

Service-account API check in dev:

```bash
./manage.py lumin8_service_account create ci-bot --group Tester > /tmp/pw
python - <<'EOF'
from tcms_api import TCMS   # pip install tcms-api; reads ~/.tcms.conf
# ~/.tcms.conf: url=http://127.0.0.1:8000/xml-rpc/ username=ci-bot password=<from /tmp/pw>
print(TCMS().exec.TestRun.filter({})[:1])
EOF
```

## 2. Automated tests

```bash
./manage.py test lumin8_auth --settings=lumin8_auth.tests.settings
make test                      # upstream suite, unchanged, overlay mode off
pylint --load-plugins=kiwi_lint plugins/lumin8_auth
npx eslint plugins/lumin8_auth/static/
```

## 3. New Azure environment (Story 6)

The operator needs Owner on the subscription or resource group, plus Global Administrator
(or Privileged Role Administrator) in the tenant.

```bash
# Optional: prepare first so existing accounts can be invited before the switch
plugins/lumin8_deploy/entra-auth-setup.sh -g <rg> --app <containerapp> \
    --bootstrap-admin first.admin@<org> --stage prepare

az containerapp exec -g <rg> -n <containerapp> \
    --command "/Kiwi/manage.py lumin8_bulk_invite --list"
az containerapp exec -g <rg> -n <containerapp> \
    --command "/Kiwi/manage.py lumin8_bulk_invite --exclude ci-user --yes"

# Clean switch to Microsoft sign-in
plugins/lumin8_deploy/entra-auth-setup.sh -g <rg> --app <containerapp> \
    --bootstrap-admin first.admin@<org> --stage switch
```

Rollout notes:
- Before the switch, give CI pipelines service accounts (`lumin8_service_account
  create`) and update their secrets. After the switch, person-account API logins are
  refused.
- Every existing session ends at the switch (research R7).

## 4. Verify user stories in the environment

| Story | Steps | Expected |
|-------|-------|----------|
| US4 | The bootstrap admin opens the site | Microsoft sign-in, then the dashboard with admin rights. `lumin8_check_auth` all OK. |
| US3 | As admin: Access → Invite. Type 3+ letters of a colleague's name, pick them, choose groups. Then invite an outside email. | The colleague is listed as pending (member, no email sent). The outsider receives a Microsoft invitation. Both are listed with the inviter and the time. |
| SC-001 | Time the colleague's first sign-in from opening the site to the dashboard, then a repeat visit with the Microsoft session still active (browser devtools, Network → "Finish") | First under 1 min (includes Microsoft guest consent for outsiders); repeat under 10 s |
| US1 | The colleague opens the site and signs in | Lands signed in with the chosen groups. Invitation shown as accepted. The person cannot see a password field anywhere. |
| US1 #3 | Sign out | Signed-out page. Opening `/` goes back through Microsoft sign-in. |
| US2 | An uninvited tenant member signs in. An admin removes the colleague, who then reloads. | Both see the no-access page. No account is created for the first. |
| US2 #3 | `curl -H 'X-MS-CLIENT-PRINCIPAL-ID: <admin oid>' -H 'X-MS-CLIENT-PRINCIPAL: <forged>' https://<host>/` with Easy Auth disabled on a staging revision | 503 "sign-in not available", and `identity_untrusted` in the logs. |
| US7 | Create a service account in the UI and copy the password. Run an automation plugin with it. Run again with a person's username and any password. | First succeeds. Second fails with "Wrong username or password", and `api_login_refused reason=not_service_account` appears in the logs. |
| US7 #6 | 10 bad `Auth.login` calls from one machine, then a correct one | The 11th is refused, and `api_address_blocked` is logged. The correct login from another machine works. |
| SC-005 | On the invite form, type 20 different 3–5 letter name fragments. Read each request time for `access/directory-search/` in devtools (or `curl -w '%{time_total}'` with the session cookie) | At least 19 of 20 under 2 s. Then invite one person and time from opening Access to "invitation sent": under 1 min |
| SC-010 | Bulk invite page with the full list | 200 accounts in under 10 min (about 2 min expected). The summary shows sent, skipped and failed counts and the elapsed time. |

## 5. Platform facts to confirm on the first environment

These come from Azure documentation and are not yet proven on this deployment (research
R1–R4, R8). Check each one, and record any difference in research.md:

1. `GET https://<host>/.auth/login/aad` without redirects returns `302` to
   `login.microsoftonline.com/<tid>/…`.
2. Easy Auth with **no client secret** signs users in (ID-token flow).
3. Forged `X-MS-*` headers sent to a protected path are stripped. Test with Easy Auth on:
   `curl` with a fake header, then check that `/lumin8_auth/access/` still demands a
   Microsoft sign-in.
4. `X-Forwarded-For` holds the real client address as its right-most entry when it
   reaches the app (`LUMIN8_AUTH_TRUSTED_PROXY_HOPS=1`).
5. A managed-identity token for Graph carries the `roles` `User.Invite.All` and
   `User.ReadBasic.All`, and `$search` on `/users` works with `User.ReadBasic.All`.
6. Forged `X-MS-*` headers sent to an **excluded** path sign nobody in:
   `curl -H 'X-MS-CLIENT-PRINCIPAL-ID: <admin oid>' -H 'X-MS-CLIENT-PRINCIPAL: <forged>' https://<host>/json-rpc/`
   with a `User.filter` call returns the upstream permission error, and
   `/lumin8_auth/signed-out/` with the same headers shows the anonymous signed-out page.
   Also confirm in the portal that the excluded paths are exactly `LUMIN8_AUTH_API_PATHS`
   plus `/lumin8_auth/signed-out/`.

## 6. Rollback / overlay removal (Principle V)

```bash
plugins/lumin8_deploy/entra-auth-setup.sh -g <rg> --app <containerapp> --disable
# set passwords for people who need them, then optionally drop overlay tables
az containerapp exec ... --command "/Kiwi/manage.py changepassword <user>"
az containerapp exec ... --command "/Kiwi/manage.py migrate lumin8_auth zero"
```

Stock password login returns. Upstream data is untouched.
