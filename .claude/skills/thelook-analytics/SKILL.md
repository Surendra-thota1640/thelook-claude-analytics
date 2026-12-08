---
name: thelook-analytics
description: Answers business questions about thelook ecommerce data (orders, sales, revenue, AOV, customers, new or repeat customers, products, categories, countries, channels or traffic sources, trends over time) using the governed MetricFlow metrics and gold marts in this repo. Use whenever someone asks "how much", "how many", "top", "trend", "compare" or "why did X change" about the business, even if they don't mention SQL, dbt or metrics.
---

# thelook analytics

Answer with **governed numbers**: MetricFlow metrics first, gold marts only for row-level
lookups. Metric logic lives in `dbt/models/semantic/_semantic.yml` (ADR 0002). Never
restate it in SQL.

## Warehouse (check first)
The same metrics run on BigQuery or Databricks (ADR 0004). `DBT_TARGET` picks the warehouse
for `mf`, the dry-run and lookups. Check it once at the start, from the repo root:
`uv run python scripts/dry_run.py --show-target`. Every dry run also prints it. If a tool
call is refused, change the command (one plain `uv ...` command, no chaining); never answer
from numbers in the docs or examples instead of a query.

| `DBT_TARGET` | Warehouse | Gold marts | Lookup SQL runs with |
|---|---|---|---|
| `dev` (default), `ci`, `parity` | BigQuery | `` `intricate-ward-516615-q8.thelook_dev_gold`.<table> `` | BigQuery MCP `execute_sql` |
| `dbx` | Databricks | `workspace.thelook_dev_gold.<table>` | `uv run python scripts/dbx_sql.py <file.sql>` |

`mf query` and `scripts/dry_run.py` follow `DBT_TARGET` on their own: the commands are the
same on both. If `mf` reports errors from the wrong warehouse, re-parse for the target:
`cd dbt && uv run dbt parse --profiles-dir . -q`. Never use the other warehouse's tools.

## Golden rules
1. **Only governed sources.** For aggregates (totals, counts, averages, rates, trends) use
   `mf query` with metrics from `reference/metrics.md`. For lists and lookups, use SQL on
   the gold marts in `reference/tables.md`. Never use staging, silver, bronze or
   `bigquery-public-data`.
2. **Dry-run before running.** Every query goes through `scripts/dry_run.py` first
   (`mf ... --explain | uv run python ../scripts/dry_run.py -`, or a .sql file). If it
   exceeds 1 GB, don't run it; narrow it instead. On Databricks the estimate comes from
   `EXPLAIN COST` (an upper bound), and `scripts/dbx_sql.py` repeats the check itself.
3. **LIMIT 100.** Use `--limit 100` on `mf query` and `limit 100` in SQL. List columns
   explicitly and never use `SELECT *`.
4. **Ask once if a term is ambiguous**, then proceed. One short question that offers the
   likely readings, such as "Revenue: net SEK (default) or gross?" or "New customers: first
   order or signup?". If the question is clear, don't ask; state your assumption instead.
5. **No metric, no invention.** If no metric fits (for example product-level revenue,
   margin or sessions), say so and offer the nearest governed alternative.

## Workflow
1. Map the question's words to metrics and dimensions using the terminology map below and
   `reference/metrics.md`. Choose the time grain and range, and resolve "last month" or
   "this year" to dates (today = the session date).
2. Start from the closest pattern in `reference/query_patterns.md`.
3. `cd dbt`, add `--explain`, and dry-run the query. Fix it if it's invalid or too large.
4. Run it with `--decimals 2 --limit 100`.
5. Answer in plain language: the headline number first, then a small table. Name the metric
   and the period, and give caveats from metrics.md (partial latest period, cohort effects,
   non-additive orders by category). Offer `--explain` SQL if asked.

## Terminology map (user word → what to use)
| User says | Use |
|---|---|
| sales, revenue, turnover | `revenue_sek` (net SEK) |
| GMV, gross sales | ambiguous: ask once (net `revenue_sek`, or gross from `fct_orders`, which isn't a governed metric) |
| orders, number of orders, purchases | `orders` (any status); `net_orders` if they mean completed or kept orders |
| AOV, basket size, average order (value) | `avg_order_value_sek` |
| new customers, first-time buyers, acquired customers | `new_customers` (by first order date) |
| repeat / returning / loyal customers, retention | `repeat_purchase_rate` (share), `repeat_customers` (count) |
| signups, registrations | not a metric: ask, then use a lookup on `dim_customers.signed_up_at` |
| market, country, region | `order_item__country` (order metrics) or `customer__country` (customer metrics) |
| category, product type | `order_item__category`; department (Men/Women) is `order_item__department` |
| channel, traffic source, acquisition source, marketing channel | `customer__traffic_source` |
| status, cancelled, returned | `order_id__order_status`, `order_item__is_cancelled_or_returned` |
| over time, trend, monthly, by week | `metric_time__month`, `metric_time__week`, etc. |
| product, brand, SKU | no product dimension: offer category, or a lookup on `fct_order_items` |
| margin, profit, cost, EUR/USD revenue | not governed metrics: say so before using gold columns |

Currency defaults to **SEK**. Revenue defaults to **net**, which excludes cancelled and
returned items.

## References
- `reference/metrics.md`: each metric's definition, grain, exclusions, pitfalls and dimensions.
- `reference/tables.md`: gold marts, their columns, grain and clustering (from the contracts).
- `reference/query_patterns.md`: 5 proven, dry-run-checked queries to adapt.
