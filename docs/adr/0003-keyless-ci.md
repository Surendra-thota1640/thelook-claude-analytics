# ADR 0003: Keyless CI with Workload Identity Federation

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

GitHub Actions needs BigQuery access for three workflows:

- `ci.yml`: every PR builds and tests all dbt models.
- `nightly.yml`: loads FX rates and rebuilds the dev datasets.
- `docs.yml`: generates dbt docs (which reads the catalog) and publishes them to GitHub Pages.

The usual shortcut is a service-account JSON key stored as a GitHub secret. That key is a
long-lived bearer credential. It works from anywhere, never expires unless someone
rotates it, and once copied (from a log, a fork, a compromised action, a laptop) it can't
be told apart from legitimate use. Google recommends against keys, and many orgs block key
creation outright with the `iam.disableServiceAccountKeyCreation` org policy.

## Decision

CI authenticates **without keys**, using **Workload Identity Federation (WIF)**:

1. Each job requests a short-lived **GitHub OIDC token** (`permissions: id-token: write`).
2. `google-github-actions/auth` exchanges it at Google STS for a federated token, then
   impersonates the `github-ci` service account. The resulting credentials last about 1
   hour, are scoped to that job, and are written as Application Default Credentials, which
   dbt (`method: oauth`), `bq` and the Python clients pick up.
3. Trust is restricted twice, both set up by `scripts/setup_wif.sh`:
   - The provider's **attribute condition** accepts tokens only from
     `Surendra-thota1640/thelook-claude-analytics`. It checks the repo name **and** the
     immutable `repository_id` and `repository_owner_id`, so a repo re-created under the
     same name doesn't match.
   - `roles/iam.workloadIdentityUser` on `github-ci` is granted only to that repo's
     `principalSet`.
4. `github-ci` has `roles/bigquery.dataEditor` and `roles/bigquery.jobUser` on the
   project, and no keys. Its key list is empty, and CI never creates one.

GitHub stores only two **non-secret identifiers** (`WIF_PROVIDER`, `WIF_SERVICE_ACCOUNT`).
They are kept as secrets for tidiness, but leaking them grants nothing.

### PR isolation

PR builds use the dbt `ci` target, so dbt writes to `ci_pr_<N>_{staging,silver,gold,semantic}`
(dbt appends each layer's schema to the `ci_pr_<N>` dataset), location US. An `always()`
step deletes them with `scripts/drop_ci_datasets.py`, which matches only that PR's
`ci_pr_<N>` names. This is the only deletion CI does.

- `dataEditor` has no `bigquery.datasets.delete` permission. Deleting works because
  BigQuery makes the creator of a dataset its OWNER, so `github-ci` can delete only the
  datasets it created.
- Runs of the same PR are queued, not cancelled, because they share these datasets.
- If cleanup fails, the sandbox's 60-day table expiry is the backstop.
- Fork PRs get no OIDC token, so they run only the lint and unit-test steps.

## Consequences

- No credential to rotate, leak or revoke. Disabling access is a single change to the
  provider or binding, and nothing has to be hunted down.
- Tokens can't be replayed outside GitHub Actions runs of this repo, and expire within
  the hour.
- Setup is more involved than pasting a key: a pool, a provider and an IAM binding.
  `scripts/setup_wif.sh` makes it repeatable and idempotent; see `docs/ci.md`.
- Project-level `bigquery.dataEditor` is broader than PR builds need. Nightly needs
  `thelook_bronze` and `thelook_dev_*`, while PRs only need their own datasets plus read
  access to sources. A later change can grant it per dataset and give PR builds a
  narrower role.
- The nightly rebuild refreshes `thelook_dev_*` from a source that changes daily, so
  recent-period values move. AI analyst eval expected values must be recomputed after it
  (`evals/run_evals.py --compute-expected`).

## Alternatives considered

| Option | Why not |
|---|---|
| SA JSON key in a GitHub secret | Long-lived, exportable bearer credential; often blocked by org policy |
| Direct WIF (grant BigQuery roles to the `principalSet`, no SA) | Works for BigQuery, but some tools still expect an SA identity. With an SA, the audit logs show one clear principal. |
| Self-hosted runner with an attached SA | Infrastructure to run and patch; overkill for this project |
