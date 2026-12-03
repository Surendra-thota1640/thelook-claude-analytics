# ADR 0001: Name dbt layers silver and gold

- **Status:** Accepted
- **Date:** 2026-12-03

## Context

The repo skeleton (CLAUDE.md, `dbt_project.yml`) originally planned three dbt layers:
`staging/`, `intermediate/` and `marts/core/`. Neither `intermediate/` nor `marts/core/`
ever held a model.

Ingestion now lands raw data in a BigQuery dataset named `thelook_bronze`, for example
`fx_rates_raw` from `ingestion/fx_loader`. Since we already use "bronze" for raw data, we
want the rest of the stack to use the same medallion names, so that one name tells you
both the folder and the dataset.

## Decision

Model folders and datasets map to medallion layers as follows:

| Layer  | Folder                | Dataset (dev)          | Materialization | Prefix         | Purpose                                            |
|--------|-----------------------|------------------------|-----------------|----------------|----------------------------------------------------|
| Bronze | n/a (ingestion/)      | `thelook_bronze`       | table (LOAD job)| `*_raw`        | Raw data as landed by in-repo loaders              |
| Bronze | `models/staging/`     | `thelook_dev_staging`  | view            | `stg_`         | One-to-one typed wrappers over sources             |
| Silver | `models/silver/`      | `thelook_dev_silver`   | table           | `int_`         | Joins, enrichment, FX conversion, sessionization   |
| Gold   | `models/gold/`        | `thelook_dev_gold`     | table           | `fct_`, `dim_` | BI-facing marts with enforced contracts            |

- **Staging keeps its name.** It is the dbt-standard layer for source wrappers, and the
  `stg_` prefix already says what the layer is.
- **The `int_` and `fct_`/`dim_` prefixes stay** (see the naming table in CLAUDE.md). The
  folder says which medallion layer a model is in; the prefix says what role it plays.
- **Silver** models are materialized as tables, not views. Several gold marts read each
  one, and tables avoid recomputing the joins and window functions every time.
- **Gold** models have contracts enforced at the folder level (`+contract: enforced: true`).
  Every column must declare a `data_type` and a description, and keys are `NOT NULL`.
- **Sandbox constraints apply to every layer:** no DML, no incremental models and no
  `partition_by`, because sandbox tables expire after 60 days. Gold tables use `cluster_by`
  (country and/or category, depending on what the grain has) instead.
- The empty `intermediate/` and `marts/core/` folders and their config were removed.

## Consequences

- Dataset names (`*_silver`, `*_gold`) tell BI users which tables are safe to query: only gold.
- Contributors familiar with the dbt-labs naming (`intermediate`/`marts`) need this
  mapping; CLAUDE.md links here.
- If a future layer is needed (e.g. a semantic or metrics layer), it should get its own
  folder and dataset rather than being mixed into gold.
