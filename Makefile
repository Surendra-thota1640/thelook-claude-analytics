.PHONY: setup lint build test docs ingest

setup:
	uv sync --all-groups
	uv run pre-commit install

lint:
	uv run ruff check .
	uv run sqlfluff lint dbt/models

build:
	cd dbt && uv run dbt run --profiles-dir .

test:
	cd dbt && uv run dbt test --profiles-dir .

docs:
	cd dbt && uv run dbt docs generate --profiles-dir . && uv run dbt docs serve --profiles-dir .

ingest:
	uv run fx-loader
