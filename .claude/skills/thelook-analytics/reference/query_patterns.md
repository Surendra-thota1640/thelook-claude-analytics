# Proven query patterns

Each pattern below was dry-run with `scripts/dry_run.py` and then executed on 2026-12-03.
Bytes are the dry-run estimates. All are far under the 1 GB budget, but dry-run again
whenever you change a pattern.

Run MetricFlow patterns from `dbt/`. To dry-run one, add `--explain` and pipe it in:

```bash
cd dbt
uv run mf query <args> --explain | uv run python ../scripts/dry_run.py -   # must print OK
uv run mf query <args> --decimals 2                                       # then run it
```

Adapt a pattern by changing metrics, dimensions, filters and dates. Keep `--limit 100`.

---

## 1. Monthly trend: revenue, orders, AOV
*"How did sales develop month by month this year?"*: **6.0 MB**

```bash
uv run mf query --metrics revenue_sek,orders,avg_order_value_sek \
  --group-by metric_time__month \
  --start-time 2026-06-01 --end-time 2026-11-30 \
  --order metric_time__month --limit 100
```
```
metric_time__month   revenue_sek  orders  avg_order_value_sek
2026-06-01           2166195.21   3525    824.90
2026-07-01           2584119.56   3974    858.80
```
Swap `month` for `week`, `quarter` or `year`. The latest month is partial and still open
to cancellations, so say so.

## 2. Category breakdown within one country
*"What sells best in Germany this year?"*: **9.8 MB**

```bash
uv run mf query --metrics revenue_sek,orders \
  --group-by order_item__category \
  --where "{{ Dimension('order_item__country') }} = 'Germany'" \
  --start-time 2026-01-01 --end-time 2026-11-30 \
  --order -revenue_sek --limit 100
```
```
order_item__category  revenue_sek  orders
Jeans                 139834.20    192
Outerwear & Coats     132752.58    129
```
`orders` per category doesn't add up to the country total (see metrics.md). Country
values are English names, for example `Brazil` and `Germany`.

## 3. Acquisition cohorts: new customers and repeat rate by channel
*"Which channel brings customers who come back?"*: **2.4 MB**

```bash
uv run mf query --metrics new_customers,repeat_purchase_rate \
  --group-by customer__traffic_source,metric_time__year \
  --start-time 2023-01-01 --end-time 2025-12-31 \
  --order metric_time__year --limit 100
```
```
metric_time__year  customer__traffic_source  new_customers  repeat_purchase_rate
2023-01-01         Search                    6644           0.46
2023-01-01         Email                     485            0.48
```
`metric_time` here is the **first order date**. Compare channels within a year, not a
2023 cohort against a 2026 cohort, because recent cohorts have had less time to reorder.

## 4. Country ranking for a quarter
*"Top markets in Q3?"*: **7.8 MB**

```bash
uv run mf query --metrics revenue_sek,orders,avg_order_value_sek \
  --group-by order_item__country \
  --start-time 2026-07-01 --end-time 2026-09-30 \
  --order -revenue_sek --limit 100
```
```
order_item__country  revenue_sek  orders  avg_order_value_sek
China                2618379.20   4332    808.89
United States        1874787.52   2902    869.16
```

## 5. Row-level lookup on a gold mart (not a metric)
*"Show the biggest orders from France in November."*: **11.5 MB**

Use SQL only for **listings and lookups**: rows of a gold table with filters and sorting,
no aggregation. Aggregates belong in MetricFlow. Save the query to a file, dry-run it, then
run it:

```sql
select
    order_id,
    customer_id,
    order_date,
    order_status,
    item_count,
    net_item_count,
    net_revenue_sek,
    gross_revenue_sek
from `intricate-ward-516615-q8.thelook_dev_gold.fct_orders`
where
    country = 'France'
    and order_date between '2026-11-01' and '2026-11-30'
order by net_revenue_sek desc
limit 100
```
```bash
uv run python scripts/dry_run.py /path/to/query.sql          # must print OK
```
Then run it on the current warehouse:

- **BigQuery** (`dev`): the BigQuery MCP `execute_sql` tool, with the SQL above.
- **Databricks** (`dbx`): write the table as `workspace.thelook_dev_gold.fct_orders` and run
  `uv run python scripts/dbx_sql.py /path/to/query.sql`. It allows one read-only query on
  the gold marts or metric views, checks the cost, and returns at most 100 rows.
```
order_id  customer_id  order_date  order_status  item_count  net_revenue_sek
61063     48747        2026-11-23  Processing    2           7910.01
106925    85495        2026-11-07  Processing    1           7851.03
```
List columns explicitly (never `SELECT *`), always include `limit 100`, and say that the
values are per-order amounts from `fct_orders`, not a governed metric.
