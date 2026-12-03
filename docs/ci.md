# CI: GitHub Actions → BigQuery

Why keyless: [ADR 0003](adr/0003-keyless-ci.md).

## Workflows (`.github/workflows/`)

| Workflow | Trigger | Steps |
|---|---|---|
| `ci.yml` | `pull_request` | pre-commit (ruff, ruff-format) → pytest (`ingestion scripts evals`) → WIF auth → sqlfluff → `dbt build --target ci` into `ci_pr_<N>_*` (US) → **always:** drop `ci_pr_<N>*` |
| `nightly.yml` | daily 04:00 UTC + manual | WIF auth → `make ingest` (FX → `thelook_bronze`) → `dbt build --target dev` (`thelook_dev_*`) |
| `docs.yml` | push to `main` + manual | WIF auth → `dbt docs generate` → upload `dbt/target/` → deploy to GitHub Pages |

Notes:
- **sqlfluff runs after auth.** Its dbt templater opens a BigQuery connection, so in
  pre-commit the hook is skipped (`SKIP=sqlfluff-lint`) and it runs as a separate step.
- **PR datasets:** `DBT_CI_DATASET=ci_pr_<N>` feeds the `ci` target in
  `dbt/profiles.yml`. dbt appends the layer, giving `ci_pr_<N>_staging`, `_silver`,
  `_gold` and `_semantic`. `scripts/drop_ci_datasets.py <N>` deletes exactly those, and
  `--dry-run` lists them. Runs of the same PR queue rather than cancel, because they share
  the datasets.
- **Fork PRs** get no OIDC token, so only pre-commit and pytest run for them.
- **GitHub Pages:** one-time setting, Settings → Pages → Source = **GitHub Actions**.
- **Nightly vs evals:** the nightly rebuild moves recent-period numbers, so run
  `uv run python evals/run_evals.py --compute-expected` before `make evals`.
- **Locally:** `cd dbt && DBT_CI_DATASET=ci_pr_0 uv run dbt build --target ci` reproduces
  a PR build; clean up afterwards with `uv run python scripts/drop_ci_datasets.py 0`.

## Workload Identity Federation

GitHub Actions authenticates to GCP with **Workload Identity Federation** (WIF): no
service-account keys exist or are stored in GitHub. `scripts/setup_wif.sh` creates the
setup. It's idempotent: it only creates what's missing and never deletes anything.

| Resource | Value |
|---|---|
| Service account | `github-ci@intricate-ward-516615-q8.iam.gserviceaccount.com` |
| Project roles | `roles/bigquery.dataEditor`, `roles/bigquery.jobUser` |
| WIF pool / provider | `github` / `github-actions` (issuer `https://token.actions.githubusercontent.com`) |
| Provider condition | `repository == 'Surendra-thota1640/thelook-claude-analytics'` **and** `repository_id == '1482594152'` **and** `repository_owner_id == '58666159'` |
| Who can impersonate the SA | `principalSet://…/workloadIdentityPools/github/attribute.repository/Surendra-thota1640/thelook-claude-analytics` |

The numeric GitHub IDs are immutable, so a different repo that later takes the same
owner/name can't use the provider.

Note: `bigquery.dataEditor` is granted at **project** level, so CI can edit or delete
tables in every dataset, `thelook_bronze` included. If CI only needs `thelook_dev_*`, grant
the role on those datasets and remove the project binding.

## GitHub secrets

Set these in Settings → Secrets and variables → Actions. `setup_wif.sh` prints them.

| Secret | Value |
|---|---|
| `WIF_PROVIDER` | `projects/161867454139/locations/global/workloadIdentityPools/github/providers/github-actions` |
| `WIF_SERVICE_ACCOUNT` | `github-ci@intricate-ward-516615-q8.iam.gserviceaccount.com` |

## Using it in a workflow

```yaml
permissions:
  contents: read
  id-token: write   # needed to request the GitHub OIDC token

steps:
  - uses: actions/checkout@v4
  - uses: google-github-actions/auth@v2
    with:
      workload_identity_provider: ${{ secrets.WIF_PROVIDER }}
      service_account: ${{ secrets.WIF_SERVICE_ACCOUNT }}
```

dbt's `method: oauth` in `dbt/profiles.yml` picks up the Application Default
Credentials that the auth action writes.

## Re-running or checking

```bash
scripts/setup_wif.sh   # safe to re-run; prints the secrets again
gcloud iam service-accounts get-iam-policy github-ci@intricate-ward-516615-q8.iam.gserviceaccount.com
gcloud iam workload-identity-pools providers describe github-actions \
  --workload-identity-pool github --location global --project intricate-ward-516615-q8
```
