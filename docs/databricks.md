# Running on Databricks (Free Edition)

The same dbt project and MetricFlow metrics run on Databricks. Why, and how results are
kept identical to BigQuery: [ADR 0004](adr/0004-warehouse-agnostic.md).

## One-time setup

1. **Databricks CLI and login** (browser OAuth, so there is no token to store):

   ```bash
   brew tap databricks/tap && brew trust databricks/tap && brew install databricks
   databricks auth login --host https://<your-workspace>.cloud.databricks.com --profile thelook
   databricks warehouses list --profile thelook   # note the id of the Serverless Starter Warehouse
   ```

2. **Environment** in the git-ignored `.env`. Load it with `set -a; source .env; set +a`:

   ```bash
   export DATABRICKS_CONFIG_PROFILE=thelook
   export DATABRICKS_HOST=<your-workspace>.cloud.databricks.com
   export DATABRICKS_WAREHOUSE_ID=<warehouse id>
   export DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/$DATABRICKS_WAREHOUSE_ID
   export DBX_CATALOG=workspace    # Free Edition's default catalog
   ```

## Load and build

```bash
make mirror                        # pin a snapshot: BigQuery thelook_snapshot + Databricks thelook_bronze
make build DBT_TARGET=dbx          # dbt build on Databricks -> <catalog>.thelook_dev_*
make semantic DBT_TARGET=dbx       # validate the metrics against Databricks
cd dbt && DBT_TARGET=dbx uv run mf query --metrics revenue_sek --group-by metric_time__month --limit 12
```

`make mirror` pins **one** snapshot on both warehouses:

1. It copies the thelook tables and `fx_rates_raw` into the BigQuery dataset
   `thelook_snapshot` with copy jobs. These are free and scan no bytes, and each table is
   labelled `thelook_snapshot=<id>`.
2. It loads that copy into `<catalog>.thelook_bronze` on Databricks.

It doesn't overwrite tables that already exist. To take a new snapshot, run
`make mirror MIRROR_ARGS=--replace`, which replaces the snapshot tables on both sides;
rebuild afterwards. BigQuery sandbox tables expire after 60 days, so take a new snapshot
at least that often.

## Parity

```bash
make build DBT_TARGET=parity       # BigQuery on thelook_snapshot -> thelook_parity_*
make build DBT_TARGET=dbx          # Databricks on the same snapshot
make parity                        # certified metrics must match -> docs/parity-results.md
```

The `parity` target is a BigQuery build pinned to the snapshot. `dev` (and the nightly
build and CI) keep reading the live public dataset, unchanged.

## Metric Views (BI and Genie)

```bash
make metric-views                  # generate metric_views/*.sql from _semantic.yml and deploy them
```

This creates `workspace.thelook_dev_metrics.mv_order_items` and `mv_customers`: the same
certified metrics as `mf`, with MetricFlow's dimension names (`metric_time__month`,
`order_item__category`, `customer__traffic_source`, …). Query them as a dashboard would:

```sql
SELECT metric_time__month, MEASURE(revenue_sek), MEASURE(avg_order_value_sek)
FROM workspace.thelook_dev_metrics.mv_order_items
GROUP BY ALL ORDER BY ALL
```

The files in `metric_views/` are generated output. To change a metric, edit `_semantic.yml`
and rerun `make metric-views`; CI fails if they are stale. `make parity` checks the views
against `mf` on both warehouses.

## AI/BI dashboard and Genie

```bash
make genie                         # Genie space "thelook: certified KPIs" on the metric views
make dashboard                     # AI/BI dashboard on the metric views, with an "Ask Genie" button
```

Both are thin consumers of the certified metrics:

- The dashboard's datasets are the metric views themselves, and every widget asks for
  `MEASURE(\`revenue_sek\`)` and so on by name.
- The Genie space is attached only to the metric views. It adds synonyms, value matching,
  a short set of instructions and sample questions, never a formula.
- Neither can define a KPI differently from `_semantic.yml`.

The first deploy prints an id; add it to `.env` (`DATABRICKS_GENIE_SPACE_ID`,
`DATABRICKS_DASHBOARD_ID`) so later deploys update the same objects and keep their URLs.

## AI analyst on Databricks

The `thelook-analytics` skill reads `DBT_TARGET` and uses that warehouse's tools:

| | BigQuery (`dev`) | Databricks (`dbx`) |
|---|---|---|
| Metrics | `mf query` | `mf query` (same command; re-parse after switching) |
| Cost guard | `scripts/dry_run.py`: BigQuery dry run, exact bytes | `scripts/dry_run.py`: `EXPLAIN COST`, table sizes read (upper bound) |
| Lookups | MCP toolbox `execute_sql` (read-only) | `scripts/dbx_sql.py` (read-only) |

`scripts/dbx_sql.py` parses the SQL (sqlglot) and only allows one query, on fully
qualified tables in `thelook_dev_gold` or `thelook_dev_metrics`. It runs the cost guard
first and returns at most 100 rows.

```bash
set -a && source .env && set +a
DBT_TARGET=dbx claude "/thelook-analytics What was net revenue in SEK from Germany in Q3 2026?"
make evals DBT_TARGET=dbx                 # Claude on Databricks -> docs/eval-results-dbx.md
make evals DBT_TARGET=dbx ANALYST=genie   # Genie, same questions -> docs/eval-results-dbx-genie.md
```

## What differs from BigQuery

- **Re-parse when you switch warehouse.** `mf` reads `target/semantic_manifest.json`, which
  holds the table names from the last `dbt parse`. After changing `DBT_TARGET`, run
  `dbt parse` (or `make semantic`) before `mf query`. Otherwise `mf` queries the other
  warehouse's tables and fails with "Access Denied".

- The `dbx` and `parity` targets read the pinned snapshot; `dev` reads the live public
  dataset, so compare `parity` with `dbx`, never `dev` with `dbx`.
- The BigQuery MCP toolbox is BigQuery-only; on Databricks the skill uses `scripts/dbx_sql.py`.
