.PHONY: setup lint build test docs ingest semantic

setup:
	uv sync --all-groups
	uv run pre-commit install

lint:
	uv run ruff check .
	uv run sqlfluff lint dbt/models

# dbt build = run + test every model, seed and snapshot in DAG order.
build:
	cd dbt && uv run dbt build --profiles-dir .

test:
	uv run pytest ingestion scripts
	cd dbt && uv run dbt test --profiles-dir .

docs:
	cd dbt && uv run dbt docs generate --profiles-dir . && uv run dbt docs serve --profiles-dir .

# FX start date comes from min(created_at) in thelook_dev_staging.stg_orders, so on a fresh
# project run `cd dbt && uv run dbt run -s stg_orders --profiles-dir .` once first.
ingest:
	uv run fx-loader

# Re-parse, then validate MetricFlow semantic models and metrics against BigQuery.
semantic:
	cd dbt && uv run dbt parse --profiles-dir . && uv run mf validate-configs
