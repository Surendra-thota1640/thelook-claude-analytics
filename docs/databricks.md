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
make mirror                        # BigQuery -> <catalog>.thelook_bronze (snapshot)
make build DBT_TARGET=dbx          # dbt build on Databricks -> <catalog>.thelook_dev_*
make semantic DBT_TARGET=dbx       # validate the metrics against Databricks
cd dbt && DBT_TARGET=dbx uv run mf query --metrics revenue_sek --group-by metric_time__month --limit 12
```

`make mirror` doesn't overwrite bronze tables that already exist. To take a new snapshot,
run `make mirror MIRROR_ARGS=--replace`. That replaces the bronze tables, so rebuild
afterwards. It runs `CREATE SCHEMA/VOLUME IF NOT EXISTS`, so the first run creates
`thelook_bronze` and its `landing` volume.

## What differs from BigQuery

- **Re-parse when you switch warehouse.** `mf` reads `target/semantic_manifest.json`, which
  holds the table names from the last `dbt parse`. After changing `DBT_TARGET`, run
  `dbt parse` (or `make semantic`) before `mf query`. Otherwise `mf` queries the other
  warehouse's tables and fails with "Access Denied".

- The `dbx` target reads the mirrored snapshot. `dev` reads the live public dataset, so
  their numbers only match for dates both hold (the parity tests use a closed window).
- `scripts/dry_run.py` and the BigQuery MCP toolbox are BigQuery-only (ADR 0004).
