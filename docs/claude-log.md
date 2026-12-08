# Claude Code log

> **Draft for review.** Claude Code reconstructed this log on 2026-12-04 because no
> hand-written log existed. Every entry says where it comes from:
>
> - **[session]**: the Claude Code session that covered steps 7 to 10. The requests,
>   approvals and corrections are on record.
> - **[git]**: commit messages and PRs only. They show *what* was built but usually not
>   *who* decided it, so those entries don't assign decisions.
>
> Edit freely: anything you remember differently wins over this draft.

## How the work was split

| | Claude Code | Me (the human) |
|---|---|---|
| **Scope** | Proposed designs and flagged conflicts with the spec | Wrote each step's spec, chose what to build and in what order |
| **Code** | Wrote nearly all SQL, Python, YAML, workflows and docs | Reviewed diffs; asked for changes |
| **Cloud** | Ran read-only checks freely; dry-ran every query | Approved every action that creates or grants something (WIF setup), and did the GitHub settings (secrets, Pages) |
| **Git** | Committed and pushed when asked | Opened and merged every PR |

## Step by step

### Steps 1 to 6: foundation [git]

| Step | PR | What was built |
|---|---|---|
| 1 | n/a | Repo skeleton with Claude Code: `CLAUDE.md`, uv, dbt, sqlfluff, ruff, pre-commit |
| 2 | #1 | Staging views over `bigquery-public-data.thelook_ecommerce`, with tests |
| 3 | #2 | `fx_loader`: Frankfurter FX rates → `thelook_bronze.fx_rates_raw`, with tests |
| 4 | #3 | Silver and gold marts with enforced contracts. ADR 0001 renames the layers to the medallion names (silver/gold) to match `thelook_bronze` |
| 5 | #4 | MetricFlow semantic layer and the 1 GB dry-run guardrail (`scripts/dry_run.py`). ADR 0002: metrics live in MetricFlow, never in prompts |
| 6 | #5 | Project agents (`sql-reviewer`, `dbt-test-writer`, `cost-guard`), hooks, permissions and `/new-model` |

- **Step 6, sql-reviewer findings applied [git]:** the review led to commit `acf407a`. It
  made `is_cancelled_or_returned` null-safe, added a test reconciling item counts with
  staging, and added an **FX staleness guard** that fails the build if a rate is more than
  5 days older than its order. The record doesn't show who chose to apply the findings.

### Step 7: analytics skill [session]

- **Claude:** built the `thelook-analytics` skill: golden rules, a terminology map, and
  references for metrics, tables and query patterns.
- **Test question:** "Which country had the biggest revenue drop last month, and why?"
  Claude ran the governed `revenue_sek` metric and found that **no country dropped**. All
  12 grew from Oct to Nov 2026. It reported that the premise was false instead of making
  up a "biggest drop".
- **Me:** decided that answered it, then asked for the commit and push.

### Step 8: MCP BigQuery access and evals [session]

- **Me:** specified the MCP Toolbox setup: read-only, limited to `thelook_dev` and
  `thelook_bronze`, and deny rules for write tools. Also specified 20 golden questions with
  SQL-verified answers, a 1% tolerance, bytes from `INFORMATION_SCHEMA.JOBS`, and
  `make evals`.
- **Claude found that `thelook_dev` doesn't exist.** dbt writes to
  `thelook_dev_{staging,silver,gold,semantic}`, so it allowed those plus `thelook_bronze`,
  and said so.
- **Claude found a gap in the toolbox docs:** prebuilt mode can't restrict datasets, so it
  shipped its own config based on the official prebuilt one. Tests confirmed that a public
  dataset is rejected and `CREATE TABLE` is blocked.
- **Claude noticed one thing about the DELETE test.** BigQuery's free tier rejected it,
  not the toolbox's write-mode check. So it added a third, deterministic layer: the
  `readonly_bq_mcp.py` hook, which allows SELECT/WITH only.
- **Claude cross-checked the expected values.** The 12 metric-backed answers from
  independent gold-mart SQL matched MetricFlow exactly.
- **Result:** 20/20 correct, median 21 s, 78.7 MB of BigQuery and $4.22 of Claude usage
  for the whole suite.
- **Me:** asked for `--limit N` / `make evals LIMIT=5` partway through.
- **Claude waited for the running full suite to finish before starting the limited run.**
  Two runs at once would have mixed up the per-question byte counts. It kept the full
  report as the committed one.
- **Guardrails caught Claude:** the existing `block_destructive_bq` hook blocked Claude's
  own test commands, because they contained the text "drop table" and "bq rm". A Claude
  Code safety check also refused a heredoc it couldn't parse. Claude rewrote both with the
  file-edit tools.

### Step 9: keyless CI [session]

- **Me:** asked for a script for the `github-ci` service account and Workload Identity
  Federation (WIF), and **asked to see it before it ran**.
- **Claude** planned it in plan mode, wrote it, then **stopped for an explicit go-ahead**
  before creating anything in the cloud.
- **Claude** pinned the trust to the repo's immutable `repository_id` and owner ID as well
  as its name. It also flagged that project-level `bigquery.dataEditor` is broader than
  needed.
- **Me:** kept the project-level grant, then approved the run. Claude verified the
  bindings and that a re-run changes nothing.
- **Me:** specified the three workflows, the `ci` target and the ADR.
- **Claude** corrected four things in that spec:
  - The ADR became **0003**, because 0002 was already taken.
  - Cleanup drops **4 datasets** (`ci_pr_<N>_staging/_silver/_gold/_semantic`), because
    dbt appends the layer name. It runs a script that refuses any other name.
  - sqlfluff moved **after** auth, because its dbt templater needs a BigQuery connection.
  - Runs of the same PR **queue instead of cancelling**, so a cancelled run's cleanup
    can't drop a dataset that a newer run is still building.
- **Claude noticed** that `bigquery.dataEditor` has no `datasets.delete`. Cleanup relies
  on BigQuery making the creator a dataset's owner. After the run, `INFORMATION_SCHEMA`
  confirmed it: 4 datasets created, 8 tables and 7 views built, 86 test queries, and no
  `ci_pr_*` datasets left.
- **Claude's mistake:** `astral-sh/setup-uv@v10` doesn't exist, because setup-uv publishes
  only full version tags. Claude had checked that the latest *release* existed, but not
  that the major-version tag did. The first CI run failed in 5 s.
- **The fix:** after the error, Claude checked every action ref against its real tags and
  every input against its `action.yml`. That found a second bug: `python-version-file` is
  not a setup-uv input.
- **Me:** set the GitHub secrets and merged. CI passed in 96 s.
- **Open item:** the `docs` workflow failed after the merge, because GitHub Pages isn't
  enabled on the repo. The one-time setting was on the PR checklist.

### Step 10: docs [session]

- **Me:** asked for the README and this log's lessons. When the log turned out not to
  exist, I chose to have Claude draft it for review rather than writing it myself or
  skipping those sections.

## Numbers

| Metric | Value | Source |
|---|---|---|
| Eval accuracy | 20/20 (100%) | `docs/eval-results.md`, 2026-12-03 |
| BigQuery per eval question | 3.9 MB average, 8.5 MB max, 78.7 MB total | `INFORMATION_SCHEMA.JOBS` |
| Claude cost per eval question | $0.21 average ($4.22 for 20) | `claude -p` JSON output |
| Tests | 94 pytest + 72 dbt data tests | `pytest`, `dbt ls --resource-type test` |
| CI (PR) duration | 96 s | GitHub Actions run 47224446623 |
| BigQuery per CI build | about 670 MB | `INFORMATION_SCHEMA.JOBS`, user `github-ci` |

## v2.0 (2026-12-07 to 2026-12-08)

Built in one Claude Code session in milestones, one PR each: M1 #11, M2 #13, M3 #14/#15,
M4 #16, M5 (this release). See [roadmap-v2](roadmap-v2.md) for what each delivered.

- **Me:** chose to evolve this repo into v2.0 rather than start a new one. I connected the
  Databricks Free workspace and CLI, approved each action on it (replacing the bronze
  tables, creating the Genie space, the eval spend), and merged every PR.
- **Claude:** wrote the portable macros, the mirror, parity, the Metric View generator,
  the dashboard and Genie definitions, the Databricks SQL tool and the eval changes. It
  stopped before every destructive or billable step.
- **Found along the way:**
  - lifetime metrics drifted between warehouses until both read one pinned snapshot;
  - Genie stores metric views under `data_sources.tables`;
  - the eval could read its answer key (also in v1.0);
  - dbt's own Databricks OAuth cache could expire and hang headless runs;
  - the user's local settings had turned off the BigQuery MCP server.
- **Got wrong:** eval stalls were first blamed on the network, and two questions were killed
  as "hung". The cause was the Mac sleeping. One killed question cost a Databricks run its
  20/20, so it was rerun with `caffeinate`.

| v2.0 number | Value | Source |
|---|---|---|
| Parity | 29/29, max diff 0 | `docs/parity-results.md`, 2026-12-07 |
| Claude evals | 20/20 BigQuery, 20/20 Databricks | `docs/eval-results.md`, `docs/eval-results-dbx.md`, 2026-12-08 |
| Genie evals | 19/20 | `docs/eval-results-dbx-genie.md`, 2026-12-08 |
| Claude cost per question | $0.21 BigQuery, $0.20 Databricks | `claude -p` JSON output |
| BigQuery per question | 3.8 MB average, 7.8 MB max | `INFORMATION_SCHEMA.JOBS` |
| Tests | 163 pytest + 72 dbt data tests | `pytest`, dbt manifest |
| CI (PR) duration | 100 s | GitHub Actions, PR #16 |
