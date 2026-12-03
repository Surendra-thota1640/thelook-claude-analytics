---
description: Scaffold a new dbt model (SQL + YAML + tests) following CLAUDE.md conventions
argument-hint: <model_name> [what it should contain / grain]
allowed-tools: Read, Grep, Glob, Edit, Write, Bash(uv:*), Bash(make:*), Bash(git status:*), Bash(git diff:*)
---

Scaffold a new dbt model: `$ARGUMENTS`

The first word is the model name. Anything after it describes what the model contains
and its grain. If the name or the grain is missing or ambiguous, ask before writing files.

## 1. Read the rules first

Read `CLAUDE.md`, `docs/adr/0001-layer-naming.md`, `dbt/dbt_project.yml`, and one existing
model plus its YAML in the target layer, to match style.

## 2. Work out the layer from the prefix

| Prefix         | Folder                | YAML file                         | Reads from                              | Materialization          |
|----------------|-----------------------|-----------------------------------|-----------------------------------------|--------------------------|
| `stg_`         | `dbt/models/staging/` | `_staging.yml` (+ `_sources.yml`) | `{{ source('thelook_ecommerce', ...) }}` or `{{ source('thelook_bronze', ...) }}` | view (folder default)   |
| `int_`         | `dbt/models/silver/`  | `_silver.yml`                     | `{{ ref() }}` to staging/silver         | table (folder default)   |
| `fct_`, `dim_` | `dbt/models/gold/`    | `_gold.yml`                       | `{{ ref() }}` to silver/staging         | table + enforced contract |

Any other prefix: stop and ask. Refuse to create the model if a file with that name already
exists anywhere under `dbt/models/`.

## 3. Write the SQL (`<folder>/<model_name>.sql`)

- Start with a comment stating the grain: `-- Grain: one row per ...`.
- Import CTEs first: one per upstream, listing columns explicitly. **Never `SELECT *`**.
- Then logic CTEs, then a final `select` with explicit columns: plain columns first,
  computed ones after (SQLFluff rule ST06).
- Staging: `cast()` every column to its type and rename `id` to `<entity>_id`; no joins.
- Gold: add `{{ config(cluster_by=[...]) }}` using `country` and/or `category` if the grain
  has them. **Never `partition_by`, never `incremental`, no DML** (sandbox).
- Money is NUMERIC. Use the as-of FX columns from `int_orders_enriched` rather than
  re-deriving FX.

## 4. Write the YAML entry (append to the layer's YAML file)

- `description:` for the model, stating the grain, plus a `description:` for every column.
- Primary key: `unique` + `not_null` (or `dbt_utils.unique_combination_of_columns`).
- `relationships` for each foreign key; `accepted_values` for enum and status columns.
- Use dbt 1.12 syntax: test arguments go under `arguments:`.
- Gold only: `data_type` on every column (`numeric(29, 2)` for money, `numeric(38, 9)` for
  rates), `constraints: [{type: not_null}]` on keys and required columns, and a model-level
  `primary_key` constraint with `warn_unenforced: false`.
- Staging on a new source: add the table, with column descriptions, to `_sources.yml`.

## 5. Verify

Run these and fix anything that fails before reporting:

1. `uv run sqlfluff lint <sql file>` (the PostToolUse hook also runs this on save).
2. `cd dbt && uv run dbt build --profiles-dir . -s <model_name>`, which runs the model and its tests.
3. Cost: `cd dbt && uv run dbt compile --profiles-dir . -s <model_name> -q`, then
   `uv run python scripts/dry_run.py dbt/target/compiled/thelook_analytics/models/<folder>/<model_name>.sql`.
   It must stay under 1 GB.

## 6. Report

List the files created or changed, the grain, the tests added, the dry-run bytes, and the
`dbt build` result. Suggest running the `sql-reviewer` agent on the new model. Don't commit.
