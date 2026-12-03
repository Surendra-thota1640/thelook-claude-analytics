# ADR 0002: Define metrics in MetricFlow, not in prompts

- **Status:** Accepted
- **Date:** 2026-12-03

## Context

We want to answer business questions ("revenue in SEK by category last quarter",
"repeat purchase rate for Facebook-acquired customers") with an LLM assistant over the
gold marts. There are two ways to give the assistant the meaning of each metric:

1. **In prompts:** describe each metric in natural language (or as example SQL) in a
   system prompt or skill, and let the model write SQL against `fct_*` / `dim_*` tables.
2. **In a semantic layer:** define metrics once in MetricFlow YAML
   (`dbt/models/semantic/`). The assistant picks metric and dimension names, and
   MetricFlow generates the SQL.

Our metrics have subtle definitions that are easy to get wrong in hand-written SQL:

- `revenue_sek` is **net** revenue: cancelled and returned items are excluded, and each
  item is converted at the latest ECB rate **on or before its order date**. A plain
  `sum(sale_price) * rate` is wrong in two ways.
- `avg_order_value_sek` divides by orders that have at least one net item. Fully
  cancelled orders don't count.
- `new_customers` and `repeat_purchase_rate` are dated by the customer's **first order**,
  not by signup date or by the order being analyzed.
- Splitting revenue by `category` needs order-item grain. Joining `fct_orders` to
  products duplicates rows (fan-out) and silently over-counts.

## Decision

Metric definitions live **only** in MetricFlow (`dbt/models/semantic/_semantic.yml`).
Prompts, BI tools and notebooks refer to metrics **by name** and never restate their logic.

- The assistant's prompt should get a **catalog** (metric names, labels, descriptions and the
  dimensions they can be grouped by), generated from `target/semantic_manifest.json`. It
  gets no formulas. (Generating this catalog is follow-up work.)
- To answer a question, the assistant chooses metrics, group-bys and filters, and calls
  `mf query` (or the equivalent API). It shows the SQL with `--explain` when asked.
- Generated or ad-hoc SQL is checked with `scripts/dry_run.py` before it runs, and is
  rejected if it would scan more than 1 GB (the sandbox budget, matching
  `maximum_bytes_billed`).
- New or changed metrics go through a PR on the YAML, like any other model change.

## Why not prompts

| Concern            | Metrics in prompts                                              | Metrics in MetricFlow                                               |
|--------------------|-----------------------------------------------------------------|---------------------------------------------------------------------|
| Consistency        | SQL is re-derived per question and can differ run to run        | One definition; every consumer gets identical SQL                   |
| Correctness        | Fan-out joins, wrong FX date, gross vs net are easy to miss     | Entity joins are many-to-one only; fan-out is refused at query time |
| Validation         | Nothing checks a prompt against the warehouse                   | `mf validate-configs` checks every metric, dimension and entity against BigQuery |
| Change control     | Prompt edits are rarely reviewed or tested                      | YAML in git, reviewed in PRs, built and tested with `make build`          |
| Reuse              | Each tool/prompt keeps its own copy                             | BI, notebooks and assistants all query the same layer               |
| Auditability       | Hard to tell which definition produced a number                 | `--explain` shows the exact SQL for any result                      |
| Cost control       | Free-form SQL may scan whole tables                             | Generated SQL reads only the gold marts it needs; dry-run gated     |
| Prompt size        | Grows with every metric and edge case                           | Catalog only; logic stays out of the context window                 |

LLMs are good at mapping a question onto named concepts, but they don't reliably re-derive
business logic the same way every time. The semantic layer makes the model handle the
first part and keeps the second deterministic.

## Consequences

- Questions are limited to defined metrics and dimensions. A question the layer can't
  express needs a new metric (a PR), not a cleverer prompt. Exploratory SQL is still
  allowed but isn't an official number.
- Customer metrics can't be split by product category, because MetricFlow refuses the
  fan-out join. That is intended. Order metrics come from `fct_order_items` so they *can*
  be split by category.
- The team needs to know MetricFlow's YAML and naming (`order_item__category`,
  `customer__traffic_source`, `metric_time__month`).
- We use the open-source `mf` CLI locally (`dbt-metricflow`), not the dbt Cloud Semantic
  Layer API. Moving to the hosted API later doesn't change the YAML.
