# Deploying to Azure Container Apps

`.github/workflows/deploy-aca.yml` builds `plugins/lumin8_kiwitcms.Dockerfile`,
pushes it to ACR and updates the Container App. It runs on push to `main`
(when `plugins/` or the workflow changes) and by hand (`workflow_dispatch`).

## Azure side: built in IDL-EaC

Everything in Azure is created by the `office-tools` stack in `Idyllias/IDL-EaC`
(runbook: `docs/runbooks/office-tools-litmus.md`), not by hand:

- the Container App `office-tools-prd-litmus` in the existing
  `office-tools-prd-cae` environment (resource group `office-tools-prd-rg`);
- its user-assigned identity `office-tools-prd-litmus-id`: pulls from the registry
  (`AcrPull`) and signs in to PostgreSQL (see `plugins/lumin8_db/README.md`);
- the Entra app `github-litmus-deploy` with a federated credential for this repo's
  `production` environment, `AcrPush` on the registry and deploy roles on that one app.

The PostgreSQL role and `litmus` database are made once by a person who is an Entra
administrator of the server (same runbook).

## Config in Infisical

Self-hosted at `https://infisical.lumin8.tech`, project `office-tools`, env `prod`.
The workflow loads only what the deploy needs:

- `/shared/az`: `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `ACR_NAME`,
  `ACA_RESOURCE_GROUP`
- `/apps/tcms`, one key each (`secret-name`): `AZURE_CLIENT_ID` (the
  `github-litmus-deploy` client id) and `ACA_APP_NAME`

The rest of `/apps/tcms` is the app's runtime settings and secrets (`KIWI_*`,
`LUMIN8_*`). They are never loaded into the CI job.

Access uses one machine identity shared by all Idyllias repos,
`github-idyllias-deploy` (id `6f0914ff-fdad-43d5-8f96-99c3f9d3882d`), with
**OIDC Auth**: issuer `https://token.actions.githubusercontent.com`, bound
subject `repo:Idyllias@236294774/*:environment:*` (any org repo, only from a job
that uses a GitHub environment, whatever its name), 15 minute tokens. Branch and
pull request jobs without an environment are refused. It is a project member with no
role, plus two additional privileges that allow reading secrets at `/shared/az` and
`/apps/tcms` in `prod` (`read-deploy-config`) and in `dev` and `stg`
(`read-deploy-config-nonprod`).

**Known limit:** because the identity trusts every org repo, any repo that can run a
job in a GitHub environment can read `/shared/az` and everything in `/apps/tcms`,
including the Django secret key. The workflow avoids loading it, but the identity can
still read it. Narrow the subject to this repo, or move the runtime secrets to a
folder the identity cannot read, before other repos are onboarded.

To onboard another repo: create its `production` environment, set the Actions
variable `INFISICAL_IDENTITY_ID` (org level works), then add a read permission
for that repo's folder (for example `/apps/<name>`) to the identity's additional
privileges.

GitHub side for this repo: the environment `production` (add required reviewers for
an approval gate) and the Actions variable `INFISICAL_IDENTITY_ID` (the identity's
id, not secret). The job must keep `environment: production`: the subjects are bound
to it.

This repo has immutable OIDC subjects on (`repo:<owner>@<id>/<repo>@<id>`), so every
trust (Infisical and the Azure federated credential) must use that form, not
`repo:Idyllias/kiwitcms`. If the repo is renamed or recreated its id changes and both
trusts must change with it.

## Notes

- Env vars set by `entra-auth-setup.sh` live on the Container App and survive
  image updates; the workflow only changes `--image`.
- Database migrations are not run by the workflow. Run them against the new
  revision if a release adds migrations
  (`az containerapp exec ... -- /Kiwi/manage.py migrate`). Check whether the stock
  image's entrypoint already does this on start.
- Tags: `:<git sha>` is what the app runs (so rollbacks are exact); `:latest`
  is for convenience only.
- Each run creates its own revision suffix (`g<sha>-<run id>-<attempt>`), so re-running
  a failed deploy on the same commit works.
