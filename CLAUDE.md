# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Stack
- Python 3.12 managed by **uv** (venv at `.venv`); bootstrap with `make setup`
- **dbt-bigquery 1.9+** — dbt project in `dbt/`; `profiles.yml` co-located there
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
  staging/      stg_* — thin wrappers over sources; one-to-one with raw tables
  intermediate/ int_* — joins and reshaping; never exposed to BI tools
  marts/core/   fct_*, dim_* — final grain facts and conformed dimensions
dbt/tests/      singular SQL tests
dbt/macros/     reusable Jinja macros
```

## Naming Conventions
| Prefix | Layer        | Example                    |
|--------|--------------|----------------------------|
| `stg_` | Staging      | `stg_orders`               |
| `int_` | Intermediate | `int_order_items_enriched` |
| `fct_` | Fact         | `fct_orders`               |
| `dim_` | Dimension    | `dim_users`                |

## Code Rules
- **Never `SELECT *`** — always list columns explicitly
- Use `{{ source('thelook_ecommerce', '<table>') }}` in staging; `{{ ref() }}` everywhere else
- Every model must have a `description:` in its YAML schema file

## Running Checks
```bash
make lint    # ruff check + sqlfluff lint dbt/models
make build   # dbt run (dev target → thelook_dev)
make test    # dbt test (schema + singular tests)
make docs    # dbt docs generate + serve
```
