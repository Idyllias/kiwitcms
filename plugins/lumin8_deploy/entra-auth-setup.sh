#!/usr/bin/env bash
# Operator script: prepare and switch a Kiwi TCMS Container App to Microsoft
# Entra sign-in (Easy Auth). See specs/002-o365-entra-login/contracts/setup-script.md.
#
# Creates no client secret and never prints a token or secret (SC-007).
# Exit codes: 0 success, 1 a step failed, 2 usage error or missing right.
set -euo pipefail

GRAPH_APP_ID="00000003-0000-0000-c000-000000000000"
SIGNED_OUT_PATH="/lumin8_auth/signed-out/"

usage() {
  cat <<'USAGE'
Usage:
  entra-auth-setup.sh --resource-group RG --app CONTAINER_APP
                      --bootstrap-admin UPN_OR_EMAIL
                      [--tenant TENANT_ID] [--app-name REGISTRATION_NAME]
                      [--public-url https://HOST] [--api-paths /json-rpc/,/xml-rpc/]
                      [--stage prepare|switch|all] [--disable] [--yes]

Options:
  -g, --resource-group RG   Resource group of the Container App.
      --app NAME            Container App name.
      --bootstrap-admin X   UPN or email of the first administrator. Not needed
                            for --stage prepare or --disable.
      --tenant TENANT_ID    Expected tenant (default: the signed-in tenant).
      --app-name NAME       App registration display name (default kiwitcms-<app>).
      --public-url URL      Canonical https origin when a custom domain is used
                            (default https://<container app fqdn>).
      --api-paths LIST      Comma-separated API path prefixes, each starting and
                            ending with / (default /json-rpc/,/xml-rpc/). Used for
                            both the Easy Auth excluded paths and
                            LUMIN8_AUTH_API_PATHS.
      --stage STAGE         prepare: steps 1-4 (app stays in password mode).
                            switch:  preflight, then steps 5-7 (flip sign-in).
                            all:     every step (default).
      --disable             Turn Easy Auth off and set LUMIN8_AUTH_MODE=off.
      --yes                 Do not ask for confirmation.
  -h, --help                Show this help.

Steps: 1 preflight, 2 app registration, 3 managed identity, 4 Graph app roles,
5 Easy Auth, 6 app settings, 7 verify (lumin8_check_auth).
Exit codes: 0 success, 1 a step failed, 2 missing right or bad usage.
USAGE
}

RG="" APP="" BOOTSTRAP="" TENANT="" APP_NAME="" PUBLIC_URL=""
API_PATHS="/json-rpc/,/xml-rpc/"
STAGE="all" DISABLE=0 YES=0 CONFIRMED=0
CURRENT_STEP="startup"

die_usage() { echo "error: $*" >&2; echo "Try --help." >&2; exit 2; }
need_right() { echo "FAIL [preflight]: missing right: $*" >&2; exit 2; }
step() { CURRENT_STEP="$1"; echo; echo "== $1"; }
fail() { echo "FAIL [$1]: $2" >&2; exit 1; }
unchanged() { echo "unchanged: $1"; }

would_change() {
  echo "would change: $1"
  if [ "$YES" -eq 1 ] || [ "$CONFIRMED" -eq 1 ]; then
    return 0
  fi
  if [ ! -t 0 ]; then
    echo "error: confirmation needed but stdin is not a terminal; use --yes" >&2
    exit 2
  fi
  local reply=""
  read -r -p "Apply this and any further changes? [y/N] " reply || reply=""
  case "$reply" in
    y|Y|yes|YES) CONFIRMED=1 ;;
    *) echo "aborted by operator"; exit 1 ;;
  esac
}

# az prints "None" for null values in tsv output.
nz() { if [ "$1" = "None" ]; then printf ''; else printf '%s' "$1"; fi; }
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
is_guid() { [[ "$1" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; }

# ---- argument parsing -------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --disable) DISABLE=1; shift ;;
    --yes) YES=1; shift ;;
    -g|--resource-group|--app|--bootstrap-admin|--tenant|--app-name|--public-url|--api-paths|--stage)
      [ $# -ge 2 ] || die_usage "$1 needs a value"
      case "$1" in
        -g|--resource-group) RG="$2" ;;
        --app) APP="$2" ;;
        --bootstrap-admin) BOOTSTRAP="$2" ;;
        --tenant) TENANT="$2" ;;
        --app-name) APP_NAME="$2" ;;
        --public-url) PUBLIC_URL="$2" ;;
        --api-paths) API_PATHS="$2" ;;
        --stage) STAGE="$2" ;;
      esac
      shift 2 ;;
    *) die_usage "unknown argument: $1" ;;
  esac
done

[ -n "$RG" ] || die_usage "--resource-group is required"
[ -n "$APP" ] || die_usage "--app is required"
[[ "$APP" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || die_usage "--app is not a valid Container App name"
[[ "$RG" =~ ^[A-Za-z0-9._()-]+$ ]] || die_usage "--resource-group contains invalid characters"
case "$STAGE" in prepare|switch|all) ;; *) die_usage "--stage must be prepare, switch or all" ;; esac
[ -n "$APP_NAME" ] || APP_NAME="kiwitcms-$APP"
[[ "$APP_NAME" =~ ^[A-Za-z0-9._\ -]+$ ]] || die_usage "--app-name contains invalid characters"
if [ -n "$TENANT" ] && ! is_guid "$TENANT"; then die_usage "--tenant must be a GUID"; fi

if [ -n "$PUBLIC_URL" ]; then
  [[ "$PUBLIC_URL" =~ ^https://[^/?#[:space:]]+$ ]] || die_usage "--public-url must be an https:// origin without a path"
fi

validate_api_paths() {
  local entry
  [ -n "$API_PATHS" ] || die_usage "--api-paths must not be empty"
  local IFS=','
  for entry in $API_PATHS; do
    [[ "$entry" =~ ^/[A-Za-z0-9._~/-]*/$ ]] || die_usage "--api-paths entry '$entry' must start and end with / and have no spaces"
    [ "$entry" != "/" ] || die_usage "--api-paths must not contain /"
    case "$entry" in
      /accounts/*|/admin/*|/lumin8_auth/*) die_usage "--api-paths entry '$entry' must not be under /accounts/, /admin/ or /lumin8_auth/" ;;
    esac
  done
  case ",$API_PATHS," in *,,*) die_usage "--api-paths has an empty entry" ;; esac
}
validate_api_paths

NEED_ADMIN=1
if [ "$DISABLE" -eq 1 ] || [ "$STAGE" = "prepare" ]; then NEED_ADMIN=0; fi
if [ "$NEED_ADMIN" -eq 1 ]; then
  [ -n "$BOOTSTRAP" ] || die_usage "--bootstrap-admin is required for the switch stage"
  [[ "$BOOTSTRAP" =~ ^[A-Za-z0-9._%+@#~-]+$ ]] || die_usage "--bootstrap-admin contains invalid characters"
fi

command -v az >/dev/null 2>&1 || die_usage "the az CLI is not installed"

RUN_PREPARE=0; RUN_SWITCH=0
case "$STAGE" in
  prepare) RUN_PREPARE=1 ;;
  switch) RUN_SWITCH=1 ;;
  all) RUN_PREPARE=1; RUN_SWITCH=1 ;;
esac

# ---- step 1: preflight ------------------------------------------------------
TID="" ME="" RG_ID=""
preflight() {
  step "1 preflight"
  if ! TID="$(az account show --query tenantId -o tsv 2>/dev/null)" || [ -z "$TID" ]; then
    need_right "az is not signed in (run 'az login')"
  fi
  if [ -n "$TENANT" ] && [ "$(lower "$TENANT")" != "$(lower "$TID")" ]; then
    need_right "az is signed in to a different tenant than --tenant (run 'az login --tenant <id>')"
  fi
  if ! ME="$(az ad signed-in-user show --query id -o tsv 2>/dev/null)" || [ -z "$ME" ]; then
    need_right "a signed-in user account (service principals are not supported)"
  fi
  RG_ID="$(az group show --name "$RG" --query id -o tsv 2>/dev/null)" || RG_ID=""
  [ -n "$RG_ID" ] || fail "preflight" "resource group '$RG' not found or not readable"

  local owner
  owner="$(az role assignment list --assignee "$ME" --include-inherited --scope "$RG_ID" \
    --query "length([?roleDefinitionName=='Owner'])" -o tsv 2>/dev/null)" || owner=0
  [ "${owner:-0}" != "0" ] || need_right "Owner on resource group '$RG' (or its subscription)"
  echo "ok: Owner on resource group"

  if [ "$DISABLE" -eq 1 ]; then
    echo "skipped: directory role check (not needed for --disable)"
  else
    local roles
    roles="$(az rest --method GET \
      --url "https://graph.microsoft.com/v1.0/me/memberOf/microsoft.graph.directoryRole" \
      --query "value[?displayName=='Global Administrator' || displayName=='Privileged Role Administrator'].displayName" \
      -o tsv 2>/dev/null)" || roles=""
    [ -n "$roles" ] || need_right "directory role Global Administrator or Privileged Role Administrator"
    echo "ok: directory role held"
  fi
  echo "tenant: $TID"
}

# ---- shared lookups ---------------------------------------------------------
FQDN=""
resolve_fqdn() {
  FQDN="$(nz "$(az containerapp show -n "$APP" -g "$RG" \
    --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null)")" || FQDN=""
  [ -n "$FQDN" ] || fail "$CURRENT_STEP" "Container App '$APP' not found in '$RG' or it has no ingress fqdn"
}

APP_ID=""
find_app_id() {
  local count
  count="$(az ad app list --display-name "$APP_NAME" \
    --query "length([?displayName=='$APP_NAME'])" -o tsv 2>/dev/null)" || fail "$CURRENT_STEP" "cannot list app registrations"
  if [ "${count:-0}" -gt 1 ]; then
    fail "$CURRENT_STEP" "$count app registrations are named '$APP_NAME'; use --app-name with a unique name"
  fi
  if [ "${count:-0}" -eq 0 ]; then APP_ID=""; return 0; fi
  APP_ID="$(az ad app list --display-name "$APP_NAME" \
    --query "[?displayName=='$APP_NAME'].appId | [0]" -o tsv 2>/dev/null)" || APP_ID=""
}

env_get() {
  nz "$(az containerapp show -n "$APP" -g "$RG" \
    --query "properties.template.containers[0].env[?name=='$1'].value | [0]" -o tsv 2>/dev/null)"
}

# ---- disable ----------------------------------------------------------------
do_disable() {
  step "disable Easy Auth"
  local enabled
  enabled="$(lower "$(nz "$(az containerapp auth show -n "$APP" -g "$RG" --query platform.enabled -o tsv 2>/dev/null)")")" || enabled=""
  if [ "$enabled" = "true" ]; then
    would_change "Easy Auth platform enabled=true -> false"
    az containerapp auth update -n "$APP" -g "$RG" --enabled false --output none \
      || fail "disable Easy Auth" "az containerapp auth update failed"
    echo "changed: Easy Auth disabled"
  else
    unchanged "Easy Auth already disabled"
  fi

  step "disable app mode"
  local mode
  mode="$(env_get LUMIN8_AUTH_MODE)"
  if [ "$mode" = "off" ]; then
    unchanged "LUMIN8_AUTH_MODE=off"
  else
    would_change "LUMIN8_AUTH_MODE '${mode:-<unset>}' -> off (creates a new revision)"
    az containerapp update -n "$APP" -g "$RG" --set-env-vars "LUMIN8_AUTH_MODE=off" --output none \
      || fail "disable app mode" "az containerapp update failed"
    echo "changed: LUMIN8_AUTH_MODE=off"
  fi
}

# ---- step 2: app registration ----------------------------------------------
step2_app_registration() {
  step "2 app registration"
  local redirect="https://$FQDN/.auth/login/aad/callback"
  local want_uris=("$redirect")
  if [ "$PUBLIC_URL" != "https://$FQDN" ]; then
    want_uris+=("$PUBLIC_URL/.auth/login/aad/callback")
  fi

  find_app_id
  if [ -z "$APP_ID" ]; then
    would_change "create app registration '$APP_NAME' (AzureADMyOrg, redirect ${want_uris[*]}, ID tokens on; no client secret)"
    APP_ID="$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg \
      --web-redirect-uris "${want_uris[@]}" --enable-id-token-issuance true \
      --query appId -o tsv)" || fail "app registration" "az ad app create failed"
    echo "changed: created app registration '$APP_NAME'"
  else
    local aud uris idt missing=0 u
    aud="$(nz "$(az ad app show --id "$APP_ID" --query signInAudience -o tsv)")" || fail "app registration" "cannot read '$APP_NAME'"
    uris="$(nz "$(az ad app show --id "$APP_ID" --query "web.redirectUris" -o tsv)")" || uris=""
    idt="$(lower "$(nz "$(az ad app show --id "$APP_ID" --query "web.implicitGrantSettings.enableIdTokenIssuance" -o tsv)")")" || idt=""
    for u in "${want_uris[@]}"; do
      if ! printf '%s\n' "$uris" | grep -Fxq -- "$u"; then missing=1; fi
    done
    if [ "$aud" = "AzureADMyOrg" ] && [ "$missing" -eq 0 ] && [ "$idt" = "true" ]; then
      unchanged "app registration '$APP_NAME'"
    else
      would_change "update app registration '$APP_NAME': audience '$aud' -> AzureADMyOrg, ensure redirect URIs, ID-token issuance (now '${idt:-unset}')"
      local all_uris=() line
      while IFS= read -r line; do
        if [ -n "$line" ]; then all_uris+=("$line"); fi
      done <<<"$uris"
      for u in "${want_uris[@]}"; do
        if ! printf '%s\n' "$uris" | grep -Fxq -- "$u"; then all_uris+=("$u"); fi
      done
      az ad app update --id "$APP_ID" --sign-in-audience AzureADMyOrg \
        --web-redirect-uris "${all_uris[@]}" --enable-id-token-issuance true \
        || fail "app registration" "az ad app update failed"
      echo "changed: updated app registration '$APP_NAME'"
    fi
  fi

  local sp
  sp="$(nz "$(az ad sp list --filter "appId eq '$APP_ID'" --query "[0].id" -o tsv 2>/dev/null)")" || sp=""
  if [ -z "$sp" ]; then
    would_change "create service principal for app registration '$APP_NAME'"
    az ad sp create --id "$APP_ID" --output none || fail "app registration" "az ad sp create failed"
    echo "changed: created service principal"
  else
    unchanged "service principal"
  fi
}

# ---- step 3: managed identity ----------------------------------------------
MI=""
step3_identity() {
  step "3 managed identity"
  MI="$(nz "$(az containerapp show -n "$APP" -g "$RG" --query identity.principalId -o tsv 2>/dev/null)")" || MI=""
  if [ -n "$MI" ]; then
    unchanged "system-assigned identity"
  else
    would_change "assign a system-assigned managed identity to '$APP'"
    MI="$(az containerapp identity assign -n "$APP" -g "$RG" --system-assigned \
      --query principalId -o tsv)" || fail "managed identity" "az containerapp identity assign failed"
    [ -n "$MI" ] || fail "managed identity" "no principal id returned"
    echo "changed: assigned system-assigned identity"
  fi
}

# ---- step 4: Graph application roles ---------------------------------------
step4_graph_roles() {
  step "4 Graph application roles"
  local graph_sp role role_id have attempt
  graph_sp="$(az ad sp show --id "$GRAPH_APP_ID" --query id -o tsv)" \
    || fail "Graph roles" "cannot read the Microsoft Graph service principal"
  for role in User.Invite.All User.ReadBasic.All; do
    role_id="$(nz "$(az ad sp show --id "$GRAPH_APP_ID" \
      --query "appRoles[?value=='$role' && contains(allowedMemberTypes,'Application')].id | [0]" -o tsv)")" || role_id=""
    [ -n "$role_id" ] || fail "Graph roles" "Graph app role '$role' not found"
    have="$(az rest --method GET \
      --url "https://graph.microsoft.com/v1.0/servicePrincipals/$MI/appRoleAssignments" \
      --query "length(value[?resourceId=='$graph_sp' && appRoleId=='$role_id'])" -o tsv)" \
      || fail "Graph roles" "cannot read app role assignments of the managed identity"
    if [ "${have:-0}" != "0" ]; then
      unchanged "Graph role $role"
      continue
    fi
    would_change "grant Graph application role $role to the managed identity"
    attempt=0
    # A freshly created identity can take a while to appear in Graph.
    until az rest --method POST \
        --url "https://graph.microsoft.com/v1.0/servicePrincipals/$MI/appRoleAssignments" \
        --headers "Content-Type=application/json" \
        --body "{\"principalId\":\"$MI\",\"resourceId\":\"$graph_sp\",\"appRoleId\":\"$role_id\"}" \
        --output none 2>/dev/null; do
      attempt=$((attempt + 1))
      if [ "$attempt" -ge 6 ]; then
        fail "Graph roles" "could not grant $role (needs Global Administrator or Privileged Role Administrator)"
      fi
      echo "retrying grant of $role ($attempt/6)..."
      sleep 10
    done
    echo "changed: granted $role"
  done
}

# ---- step 5: Easy Auth ------------------------------------------------------
step5_easy_auth() {
  step "5 Easy Auth"
  find_app_id
  [ -n "$APP_ID" ] || fail "Easy Auth" "app registration '$APP_NAME' not found; run --stage prepare first"

  local issuer="https://login.microsoftonline.com/$TID/v2.0"
  local cur_client cur_issuer
  cur_client="$(nz "$(az containerapp auth show -n "$APP" -g "$RG" \
    --query "identityProviders.azureActiveDirectory.registration.clientId" -o tsv 2>/dev/null)")" || cur_client=""
  cur_issuer="$(nz "$(az containerapp auth show -n "$APP" -g "$RG" \
    --query "identityProviders.azureActiveDirectory.registration.openIdIssuer" -o tsv 2>/dev/null)")" || cur_issuer=""
  if [ "$(lower "$cur_client")" = "$(lower "$APP_ID")" ] && [ "$cur_issuer" = "$issuer" ]; then
    unchanged "Microsoft provider (client id and issuer)"
  else
    would_change "Microsoft provider: client id '${cur_client:-<unset>}' -> '$APP_ID', issuer -> $issuer (no client secret)"
    az containerapp auth microsoft update -n "$APP" -g "$RG" \
      --client-id "$APP_ID" --issuer "$issuer" --yes --output none \
      || fail "Easy Auth" "az containerapp auth microsoft update failed"
    echo "changed: Microsoft provider"
  fi

  local excluded="$API_PATHS,$SIGNED_OUT_PATH"
  local want_sorted cur_sorted enabled action https
  want_sorted="$(printf '%s\n' "$excluded" | tr ',' '\n' | LC_ALL=C sort)"
  cur_sorted="$(az containerapp auth show -n "$APP" -g "$RG" \
    --query "globalValidation.excludedPaths" -o tsv 2>/dev/null | LC_ALL=C sort)" || cur_sorted=""
  if [ "$cur_sorted" = "None" ]; then cur_sorted=""; fi
  enabled="$(lower "$(nz "$(az containerapp auth show -n "$APP" -g "$RG" --query platform.enabled -o tsv 2>/dev/null)")")" || enabled=""
  action="$(nz "$(az containerapp auth show -n "$APP" -g "$RG" --query globalValidation.unauthenticatedClientAction -o tsv 2>/dev/null)")" || action=""
  https="$(lower "$(nz "$(az containerapp auth show -n "$APP" -g "$RG" --query httpSettings.requireHttps -o tsv 2>/dev/null)")")" || https=""
  if [ "$enabled" = "true" ] && [ "$action" = "RedirectToLoginPage" ] && [ "$https" = "true" ] \
     && [ "$cur_sorted" = "$want_sorted" ]; then
    unchanged "Easy Auth platform settings"
  else
    would_change "Easy Auth: enabled '${enabled:-unset}' -> true, action '${action:-unset}' -> RedirectToLoginPage, require https '${https:-unset}' -> true, excluded paths -> $excluded"
    az containerapp auth update -n "$APP" -g "$RG" --enabled true \
      --unauthenticated-client-action RedirectToLoginPage --require-https true \
      --excluded-paths "$excluded" --output none \
      || fail "Easy Auth" "az containerapp auth update failed"
    echo "changed: Easy Auth platform settings"
  fi
}

# ---- step 6: app settings ---------------------------------------------------
step6_app_settings() {
  step "6 app settings"
  local oid
  oid="$(nz "$(az ad user show --id "$BOOTSTRAP" --query id -o tsv 2>/dev/null)")" || oid=""
  if [ -z "$oid" ]; then
    # Guests have an #EXT# UPN; find them by mail.
    oid="$(nz "$(az ad user list --filter "mail eq '$BOOTSTRAP'" --query "[0].id" -o tsv 2>/dev/null)")" || oid=""
  fi
  [ -n "$oid" ] || fail "app settings" "bootstrap admin '$BOOTSTRAP' not found by UPN or mail"
  is_guid "$oid" || fail "app settings" "bootstrap admin lookup returned a non-GUID id"

  local names=(LUMIN8_AUTH_MODE LUMIN8_ENTRA_TENANT_ID LUMIN8_AUTH_PUBLIC_URL LUMIN8_AUTH_API_PATHS LUMIN8_BOOTSTRAP_ADMIN_OID)
  local wants=("entra" "$TID" "$PUBLIC_URL" "$API_PATHS" "$oid")
  local changes=() desc="" i cur
  for i in 0 1 2 3 4; do
    cur="$(env_get "${names[$i]}")"
    if [ "$cur" != "${wants[$i]}" ]; then
      changes+=("${names[$i]}=${wants[$i]}")
      desc="$desc ${names[$i]}: '${cur:-<unset>}' -> '${wants[$i]}';"
    fi
  done
  if [ "${#changes[@]}" -eq 0 ]; then
    unchanged "app settings"
  else
    would_change "env vars on '$APP' (creates a new revision):$desc"
    az containerapp update -n "$APP" -g "$RG" --set-env-vars "${changes[@]}" --output none \
      || fail "app settings" "az containerapp update failed"
    echo "changed: app settings"
  fi
}

# ---- step 7: verify ---------------------------------------------------------
step7_verify() {
  step "7 verify"
  local out attempt=0
  while :; do
    attempt=$((attempt + 1))
    if out="$(az containerapp exec -n "$APP" -g "$RG" --command "/Kiwi/manage.py lumin8_check_auth" 2>&1)"; then
      break
    fi
    if [ "$attempt" -ge 5 ]; then
      printf '%s\n' "$out"
      fail "verify" "lumin8_check_auth failed"
    fi
    echo "check not ready, retrying ($attempt/5)..."
    sleep 20
  done
  printf '%s\n' "$out"
  if printf '%s\n' "$out" | grep -q '^FAIL'; then
    fail "verify" "lumin8_check_auth reported FAIL"
  fi
  echo "verified"
}

# ---- main -------------------------------------------------------------------
preflight

if [ "$DISABLE" -eq 1 ]; then
  do_disable
  echo; echo "done"
  exit 0
fi

step "resolve environment"
resolve_fqdn
if [ -z "$PUBLIC_URL" ]; then PUBLIC_URL="https://$FQDN"; fi
echo "container app fqdn: $FQDN"
echo "public url: $PUBLIC_URL"

if [ "$RUN_PREPARE" -eq 1 ]; then
  step2_app_registration
  step3_identity
  step4_graph_roles
fi
if [ "$RUN_SWITCH" -eq 1 ]; then
  step5_easy_auth
  step6_app_settings
  step7_verify
fi

echo; echo "done"
