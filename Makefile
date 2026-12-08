.PHONY: setup lint build test docs ingest mirror semantic parity metric-views metric-views-check dashboard genie toolbox evals

# Warehouse for dbt and mf: dev (BigQuery, default) or dbx (Databricks). ADR 0004.
#   make build DBT_TARGET=dbx
DBT_TARGET ?= dev
export DBT_TARGET

# Databricks: hand dbt a fresh token from the CLI (see dbt/profiles.yml, docs/databricks.md).
ifeq ($(DBT_TARGET),dbx)
DBT_DATABRICKS_TOKEN ?= $(shell databricks auth token $(if $(DATABRICKS_CONFIG_PROFILE),--profile $(DATABRICKS_CONFIG_PROFILE)) -o json 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)['access_token'])" 2>/dev/null)
export DBT_DATABRICKS_TOKEN
endif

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
	uv run pytest ingestion scripts evals
	cd dbt && uv run dbt test --profiles-dir .

docs:
	cd dbt && uv run dbt docs generate --profiles-dir . && uv run dbt docs serve --profiles-dir .

# FX start date comes from min(created_at) in thelook_dev_staging.stg_orders, so on a fresh
# project run `cd dbt && uv run dbt run -s stg_orders --profiles-dir .` once first.
ingest:
	uv run fx-loader

# Pin one snapshot of thelook + fx_rates_raw on both warehouses: BigQuery copy jobs into
# thelook_snapshot, then that copy into Databricks <catalog>.thelook_bronze. Free on the
# BigQuery side (copy jobs, tabledata.list). Needs .env loaded; see docs/databricks.md.
# Existing tables are kept unless you pass MIRROR_ARGS=--replace.
mirror:
	uv run dbx-mirror $(MIRROR_ARGS)

# Re-parse, then validate MetricFlow semantic models and metrics against BigQuery.
semantic:
	cd dbt && uv run dbt parse --profiles-dir . && uv run mf validate-configs

# Certified metrics must match across warehouses (scripts/parity.yml, ADR 0004). Compares
# the parity target (BigQuery on the snapshot; dry-run first) with dbx (Databricks), writes
# docs/parity-results.md, fails on any difference. Build both targets first; needs .env.
parity:
	uv run python scripts/parity.py

# Databricks Metric Views generated from _semantic.yml (ADR 0004): writes metric_views/*.sql
# and deploys them to <catalog>.thelook_dev_metrics. Never edit the generated files.
# metric-views-check fails if they are stale (also run in CI). Deploy needs .env loaded.
metric-views:
	cd dbt && DBT_TARGET=dev uv run dbt parse --profiles-dir . -q
	uv run python scripts/export_metric_views.py --deploy

metric-views-check:
	cd dbt && DBT_TARGET=dev uv run dbt parse --profiles-dir . -q
	uv run python scripts/export_metric_views.py --check

# BI on the certified metrics (Databricks, ADR 0004). Both only reference metrics by name.
#   genie:     Genie space on the metric views (genie/thelook_certified_kpis.json)
#   dashboard: AI/BI dashboard (dashboards/thelook_certified_kpis.lvdash.json), linked to Genie
# First deploy prints an id to add to .env; later deploys update in place. Needs .env loaded.
genie:
	uv run python scripts/deploy_genie.py

dashboard:
	scripts/deploy_dashboard.sh

# MCP Toolbox for Databases: the BigQuery MCP server in .mcp.json. Pinned, checksum-verified.
TOOLBOX_VERSION := 1.18.0
TOOLBOX_SHA256 := effe4c8c599f4c36171a05199f620ae6914f39e66f03b638f04355762c8d812c

toolbox: .tools/toolbox

.tools/toolbox:
	@test "$$(uname -sm)" = "Darwin arm64" || { echo "Pinned checksum is darwin/arm64 only; see docs/claude-setup.md"; exit 1; }
	mkdir -p .tools
	curl -sSfL -o .tools/toolbox.download https://storage.googleapis.com/mcp-toolbox-for-databases/v$(TOOLBOX_VERSION)/darwin/arm64/toolbox
	echo "$(TOOLBOX_SHA256)  .tools/toolbox.download" | shasum -a 256 -c -
	chmod +x .tools/toolbox.download
	mv .tools/toolbox.download .tools/toolbox

# Golden-question evals of the AI analysts, per warehouse (ADR 0004). DBT_TARGET picks the
# warehouse; ANALYST=genie scores the Databricks Genie space instead of Claude.
#   make evals                           Claude on BigQuery (dev)  -> docs/eval-results.md
#   make evals DBT_TARGET=dbx            Claude on Databricks      -> docs/eval-results-dbx.md
#   make evals DBT_TARGET=dbx ANALYST=genie   Genie on Databricks  -> docs/eval-results-dbx-genie.md
# `make evals LIMIT=5` runs only the first 5 questions. After `make build`, recompute the
# target's expected values: `uv run python evals/run_evals.py --target <t> --compute-expected`.
# Databricks targets need .env loaded.
LIMIT ?=
ANALYST ?= claude

# caffeinate (macOS) keeps the machine awake: sleep kills open warehouse connections, and a
# run then stalls on dead sockets.
CAFFEINATE := $(shell command -v caffeinate >/dev/null 2>&1 && echo caffeinate -i)

evals: toolbox
	$(CAFFEINATE) uv run python evals/run_evals.py --target $(DBT_TARGET) --analyst $(ANALYST) $(if $(LIMIT),--limit $(LIMIT))
