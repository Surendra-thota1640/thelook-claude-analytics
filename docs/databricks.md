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
build, CI and the evals) keep reading the live public dataset, unchanged.

## What differs from BigQuery

- **Re-parse when you switch warehouse.** `mf` reads `target/semantic_manifest.json`, which
  holds the table names from the last `dbt parse`. After changing `DBT_TARGET`, run
  `dbt parse` (or `make semantic`) before `mf query`. Otherwise `mf` queries the other
  warehouse's tables and fails with "Access Denied".

- The `dbx` and `parity` targets read the pinned snapshot; `dev` reads the live public
  dataset, so compare `parity` with `dbx`, never `dev` with `dbx`.
- `scripts/dry_run.py` and the BigQuery MCP toolbox are BigQuery-only (ADR 0004).
