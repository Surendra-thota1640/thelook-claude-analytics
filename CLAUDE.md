# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Stack
- Python 3.12 managed by **uv** (venv at `.venv`); bootstrap with `make setup`
- **dbt-bigquery 1.9+** — dbt project in `dbt/`; `profiles.yml` co-located there
- **dbt-databricks** — second target `dbx` (`DBT_TARGET=dbx`); same models and metrics (docs/adr/0004, docs/databricks.md)
- **SQLFluff** (BigQuery dialect, dbt templater) + **Ruff** for linting; **pre-commit** enforces both on commit

## GCP / Sandbox Rules
- Project: `intricate-ward-516615-q8`; source: `bigquery-public-data.thelook_ecommerce` (US multi-region)
- All datasets use `location: US`; dev target writes to `thelook_dev`
- **SANDBOX tier — no DML.** Use only `view` or `table` materializations; no incremental models
- Tables expire after 60 days — **no date partitioning**
- **Ask before any destructive BQ command** (DROP TABLE, TRUNCATE, DELETE, `bq rm`)

## Folder Layout
```
dbt/models/
  staging/      stg_* — views; thin wrappers over sources; one-to-one with raw tables
  silver/       int_* — tables; joins and reshaping; never exposed to BI tools (see docs/adr/0001)
  gold/         fct_*, dim_* — tables; final grain facts and conformed dimensions
  semantic/     MetricFlow semantic models + metrics (and metricflow_time_spine); see docs/adr/0002
dbt/tests/      singular SQL tests
dbt/macros/     reusable Jinja macros
ingestion/      uv workspace packages that land raw data in thelook_bronze (e.g. fx_loader → `make ingest`)
```

Gold models have **enforced contracts** (set in `dbt_project.yml`): every column needs
`data_type` (NUMERIC with explicit precision, e.g. `numeric(29, 2)`) and a `description`.
Cluster gold tables with `cluster_by` (country/category where the grain has them); never `partition_by`.

## Naming Conventions
| Prefix | Layer        | Example                    |
|--------|--------------|----------------------------|
| `stg_` | Staging      | `stg_orders`               |
| `int_` | Intermediate | `int_order_items_enriched` |
| `fct_` | Fact         | `fct_orders`               |
| `dim_` | Dimension    | `dim_users`                |

## Code Rules
- **Never `SELECT *`** — always list columns explicitly
- **Portable SQL** — must run on BigQuery and Databricks: no `countif`/`date_diff`/`timestamp_diff`/`int64`/bare `numeric`;
  use `dbt/macros/portable.sql` (`decimal_type`, `float_type`, `utc_date`, `fx_convert`) and `dbt.datediff`
- Use `{{ source('thelook_ecommerce', '<table>') }}` in staging; `{{ ref() }}` everywhere else
- Every model must have a `description:` in its YAML schema file

## Running Checks
```bash
make lint    # ruff check + sqlfluff lint dbt/models
make build   # dbt build: run + test all models (dev target → thelook_dev)
make test    # pytest (ingestion, scripts) + dbt test (schema + singular tests)
make docs    # dbt docs generate + serve
make semantic # dbt parse + mf validate-configs (MetricFlow, checked against BigQuery)
make ingest  # fx-loader: Frankfurter FX rates → thelook_bronze.fx_rates_raw
make mirror  # dbx-mirror: snapshot thelook + FX rates → Databricks <catalog>.thelook_bronze
make toolbox # install pinned MCP Toolbox (BigQuery MCP server in .mcp.json, read-only)
make evals   # golden-question evals via `claude -p` → docs/eval-results*.md (DBT_TARGET=dbx; ANALYST=genie)
```

## Metrics & ad-hoc SQL
- Metrics are defined **only** in `dbt/models/semantic/_semantic.yml`; query them with
  `cd dbt && uv run mf query --metrics revenue_sek --group-by metric_time__month,order_item__category`.
  Never re-derive metric logic in SQL or prompts (ADR 0002).
- Databricks Metric Views in `metric_views/` are **generated** from `_semantic.yml` (`make metric-views`); never edit them by hand.
- Before running ad-hoc or generated SQL, dry-run it: `uv run python scripts/dry_run.py <file.sql|->`
  (fails if > 1 GB; pipe `mf query ... --explain` into it with `-`). It follows `DBT_TARGET`:
  a BigQuery dry run, or `EXPLAIN COST` on Databricks (`dbx`).
- Lookup SQL on Databricks goes through `scripts/dbx_sql.py` (read-only, gold marts and metric
  views only, cost-checked, 100 rows); on BigQuery through the read-only MCP toolbox.
