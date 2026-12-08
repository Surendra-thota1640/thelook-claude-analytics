# Changelog

## v2.0.0 (2026-12-08): one semantic layer, any warehouse

The same certified KPIs return the same numbers whether Claude or a BI tool asks, on
BigQuery or Databricks. This repo was evolved in place, not forked: `_semantic.yml` is still
the only KPI definition, and BigQuery stayed green throughout ([ADR 0004](docs/adr/0004-warehouse-agnostic.md),
[roadmap](docs/roadmap-v2.md)).

### Added
- **Databricks target** (`DBT_TARGET=dbx`, #11)
  - The same dbt models run on Databricks via portable SQL macros (`dbt/macros/portable.sql`).
  - `make mirror` copies a pinned snapshot of the source to Databricks.
- **Certified metrics and parity** (#13)
  - Every metric carries `meta.certified` and an owner.
  - `make parity` compares every certified metric across BigQuery, Databricks and the Metric
    Views: 29/29, max difference 0, on a pinned snapshot.
- **BI on Databricks** (#14, #15)
  - Unity Catalog Metric Views generated from `_semantic.yml` (`make metric-views`); CI fails if
    they drift.
  - An AI/BI dashboard (`make dashboard`) and a Genie space (`make genie`), both on those views.
- **AI analyst per warehouse** (#16)
  - The `thelook-analytics` skill follows `DBT_TARGET`.
  - Cost guard on both warehouses: a BigQuery dry run, or Databricks `EXPLAIN COST`.
  - Read-only Databricks SQL tool (`scripts/dbx_sql.py`).
  - Portable golden questions, scored for Claude on both warehouses and for Genie.

### Results
- Claude: **20/20** on BigQuery and **20/20** on Databricks, on the same 20 questions with
  identical expected answers.
- Genie: **19/20**. It answers "signups" with the new-customer count instead of declining.

### Fixed
- The eval could read its own answer key (also in v1.0). The analyst is now denied `evals/`
  and the result reports.
- The evals load their MCP servers explicitly, so local settings can't change which tools
  the analyst gets.
- A timed-out eval question now kills its whole process tree and gets one retry, noted in
  the report. Wrong answers are never retried.

### Changed
- `evals/golden_questions.yaml`:
  - SQL is portable, with a `{gold}` placeholder;
  - `expected` is now a map per dbt target;
  - new `scope: lookup` marks questions that need row-level SQL.
- `scripts/dry_run.py` follows `DBT_TARGET`.
- `make evals` takes `DBT_TARGET` and `ANALYST`, and keeps the Mac awake (`caffeinate`).

## v1.0.0 (2026-12-04): governed AI analyst on BigQuery

- dbt staging → silver → gold on `thelook_ecommerce`, with ECB FX conversion to SEK and
  enforced contracts on gold.
- 7 MetricFlow metrics as the only KPI definitions (ADR 0002).
- A Claude Code skill, a read-only BigQuery MCP toolbox (three layers), hooks and agents.
- 20 golden-question evals: 20/20.
- Keyless CI with Workload Identity Federation, per-PR datasets, nightly build and dbt docs
  on GitHub Pages.
