# ADR 0004: One semantic layer across BigQuery and Databricks

- **Status:** Proposed (v2.0, milestone M1: `v2/m1-databricks-target`)
- **Date:** 2026-12-07

## Context

The AI analyst and the gold marts run on BigQuery. We want the same solution on a
Databricks Free Edition workspace, with the core idea of ADR 0002 unchanged: **certified
KPIs are defined once, in the semantic layer, never in prompts**. In practice that means:

- Claude and BI tools on either warehouse must return the **same number** for the same
  question.
- A KPI must not have two hand-maintained definitions (MetricFlow and a Databricks
  Metric View, say). Two copies drift, and then Claude and the dashboard disagree.

MetricFlow already generates SQL for both BigQuery and Databricks from the same YAML. What
ties us to BigQuery is the layer underneath it: the dbt SQL, the gold contract types, where
the raw data lives, and the tools around them (dry-run cost guard, BigQuery MCP toolbox).

## Decision

1. **One dbt project, two targets.** `dev` (BigQuery) and `dbx` (Databricks), selected
   with `DBT_TARGET`. `mf` follows the same profile, so `DBT_TARGET=dbx mf query ...`
   runs the same metric on Databricks. No fork, no second copy of the models.
2. **Portable SQL, with dialect differences kept in macros.** Plain ANSI spellings where
   both warehouses accept them (`bigint`, `string`, `boolean`, `sum(case ...)` instead of
   `countif`, `dbt.datediff`). The rest is in `dbt/macros/portable.sql`:
   `decimal_type`, `float_type`, `geography_type`, `utc_date`, `fx_convert`. Models never
   branch on `target.type` themselves.
3. **Gold contracts use portable types**: `bigint`, `boolean`, `decimal(p, s)`. Gold amount
   columns are cast explicitly to their contract type, because Spark infers different
   decimal precisions than BigQuery.
4. **Both warehouses read the same data.** thelook is regenerated daily, so comparing live
   data across warehouses proves nothing. `dbx-mirror` (`make mirror`) copies a snapshot of
   the thelook tables and `fx_rates_raw` into `<catalog>.thelook_bronze`. It reads with
   `tabledata.list`, which scans no bytes. Each snapshot is tagged with the
   `thelook.snapshot` table property. Parity tests (next step) compare a closed date window
   that both warehouses hold.
5. **MetricFlow stays the only place a KPI is defined.** For Databricks-native BI (AI/BI
   dashboards, Genie), Unity Catalog Metric Views will be **generated** from
   `semantic_manifest.json` and deployed with a bundle. They are build output and are never
   edited by hand.
6. **"Certified" means checked, not just declared.** A metric is certified when it is in
   `_semantic.yml` with `meta: {certified: true, owner: ...}` **and** its parity test passes:
   `mf` on BigQuery = `mf` on Databricks = `MEASURE()` on the generated Metric View, over a
   fixed window and a fixed set of slices. Counts must match exactly; amounts may differ
   by at most 0.01.

## Keeping results identical

These are the known ways two warehouses can return different numbers from the "same" SQL,
and how each is handled:

| Trap | BigQuery | Databricks | Handling |
|---|---|---|---|
| Bare `NUMERIC`/`DECIMAL` | NUMERIC(38, 9) | DECIMAL(10, 0): truncates | `decimal_type(p, s)` always passes precision on Databricks |
| Parameterized CAST | not allowed | required | same macro: `numeric` on BigQuery |
| Decimal division | rounds to 9 dp | keeps 6 dp for (38, 9) operands | `fx_convert` narrows operands to (18, 9) and rounds to 9 dp after each step, like BigQuery |
| Timestamp → date | always UTC | session time zone | `utc_date()` |
| Week start | `WEEK` starts Sunday | Monday | check `metric_time__week` in the parity test before certifying weekly views |
| Float sums | order-dependent | order-dependent | money is decimal end to end; floats only for lat/long |
| `countif`, `date_diff`, `timestamp_diff` | BigQuery-only | n/a | `sum(case ...)`, `dbt.datediff` |
| Data | live, regenerated daily | snapshot | same snapshot + closed window |

## Consequences

- BigQuery output does not change. On BigQuery every macro renders the SQL it had before.
  The spike's `make build` passed 87/87 with contracts enforced.
- `make build|semantic DBT_TARGET=dbx` builds on Databricks once a workspace is configured
  (see `docs/databricks.md`).
- The cost guard (`scripts/dry_run.py`) is BigQuery-only. Databricks has no
  bytes-scanned dry run. There the guard is `EXPLAIN` for validity, plus the SQL warehouse's
  statement timeout and the 100-row limit in the skill. That is a weaker guarantee, and we
  accept it for the Free Edition sandbox.
- Still to do, in order: a parity runner (`make parity`), the Metric View generator and
  bundle, a read-only Databricks MCP/SQL tool for the skill, and running `make evals`
  per target.
