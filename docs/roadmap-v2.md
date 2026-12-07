# v2.0 roadmap: one semantic layer, any warehouse

v1.0 (tag `v1.0.0`) answers business questions from BigQuery through governed MetricFlow
metrics. v2.0 keeps that core idea and adds Databricks: **the same certified KPIs return
the same numbers whether Claude or a BI tool asks, on either warehouse**. Design:
[ADR 0004](adr/0004-warehouse-agnostic.md).

Rules for every milestone:

- It evolves this repo; there is no fork or copy. `_semantic.yml` stays the only KPI
  definition.
- BigQuery stays green: CI, `make build`, and 20/20 on `make evals`.
- One PR into `main` per milestone.

| # | Milestone | Done when |
|---|---|---|
| M1 | **Databricks target**: portable SQL, `dbx` profile, `make mirror` | `make build` and `make semantic` pass on both warehouses |
| M2 | **Parity and certification**: `make parity`, `meta.certified` on metrics | every certified metric matches across warehouses (counts exact, amounts within 0.01) over a closed window |
| M3 | **BI on Databricks**: Metric Views generated from the semantic manifest, deployed with a bundle; AI/BI dashboard and Genie on top | dashboard numbers = `mf` numbers (part of `make parity`) |
| M4 | **AI analyst per warehouse**: skill takes `DBT_TARGET`, read-only Databricks SQL tool, per-warehouse cost guard | `make evals` 20/20 on both warehouses |
| M5 | **Release v2.0.0**: README, results table, docs, tag | CI green, tag `v2.0.0` |

Status: **M1 done** (2026-12-07).

- `make build`: 87/87 on both warehouses, contracts enforced.
- `make semantic`: 0 errors on both.
- Snapshot `20261207T214751Z`: 7 tables mirrored, row counts equal to BigQuery.
- First parity check: `revenue_sek`, `orders` and `avg_order_value_sek` by month,
  Aug–Oct 2026, are identical to the cent on BigQuery and Databricks.

Status: **M2 done** (2026-12-07). `make parity` (BigQuery and Databricks both on snapshot
`20261207T223517Z`): **29/29 checks match** with max diff 0 across
7 certified metrics and 8 slices (month, week, country, category, order status, traffic
source); see [parity-results](parity-results.md). Weeks start on Monday on both warehouses.

Follow-ups:
- ~~Pin BigQuery to the same snapshot for parity runs~~: done. `make mirror` pins
  `thelook_snapshot` on BigQuery and loads that copy into Databricks; the `parity` target
  reads it.
- Name the gold primary-key constraints (Databricks warns about unnamed ones).


- Done: Metric Views are generated from `_semantic.yml` (`make metric-views`,
  `scripts/export_metric_views.py`) and deployed to `workspace.thelook_dev_metrics`. CI
  fails if they are stale.
- Done: `make parity` compares three sources (BigQuery `mf`, Databricks `mf`, and the
  Databricks Metric Views queried with `MEASURE()` like a dashboard): **29/29 match, max
  diff 0**.
- Done: an AI/BI dashboard (`make dashboard`) and a Genie space (`make genie`) on the Metric
  Views, linked by an "Ask Genie" button. Genie's answers to golden questions match `mf`
  exactly: 2025 revenue 17,059,051.22 SEK; top country Q3 2026 China, 2,601,265.36 SEK;
  new Search customers 2024, 8,710. It declines uncertified questions (signups).

Status: **M3 done** (2026-12-08).
