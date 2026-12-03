# Metrics catalog

**Source of truth:** `dbt/models/semantic/_semantic.yml`. This file explains what each
metric *means*; it deliberately contains no formulas (ADR 0002). To see the exact logic,
read the metric and its measure in the YAML (`grep -n "name: <metric>"`), or run the query
with `--explain` to see the generated SQL. Never rebuild a metric in hand-written SQL.

Run every query from `dbt/`: `uv run mf query --metrics <m> --group-by <dims> --limit 100`.
After any change to the YAML, run `make semantic` (or `dbt parse`) first, because `mf`
reads `target/semantic_manifest.json`.

## Time axis

`metric_time` is each metric's own date:

- **Order metrics** (`revenue_sek`, `orders`, `net_orders`, `avg_order_value_sek`): the
  order date (UTC).
- **Customer metrics** (`new_customers`, `repeat_customers`, `repeat_purchase_rate`): the
  customer's **first order date**. It is not the signup date and not the date of the
  order you are looking at.

Grain options: `metric_time__day|week|month|quarter|year`. Filter time with
`--start-time YYYY-MM-DD --end-time YYYY-MM-DD`.

## Order metrics (semantic model `order_items`, on `fct_order_items`)

Dimensions: `metric_time`, `order_item__country`, `order_item__category`,
`order_item__department`, `order_item__is_cancelled_or_returned`, `order_id__order_status`,
`customer__traffic_source`, `customer__country`.

### `revenue_sek`: Revenue (SEK)
- **Definition:** net revenue in Swedish kronor.
- **Grain:** order item; can be split exactly by category.
- **Exclusions:** cancelled and returned items count as 0.
- **FX:** USD prices are converted at the latest ECB rate on or before each order date.
  There is no fallback rate. A rate more than 5 days stale fails the build.
- **Pitfalls:** this is not gross revenue and not USD. For gross or USD/EUR amounts,
  `fct_orders` has columns, but they are not governed metrics, so say so when you report them.
  Recent months can still change, because orders that are now Processing may later be
  cancelled or returned.

### `orders`: Orders
- **Definition:** count of distinct orders, any status (cancelled and returned included).
- **Pitfalls:** split by category, an order with items in 3 categories counts once in each
  category, so the category rows add up to more than the total. Report the total from an
  unsplit query.

### `net_orders`: Net orders
- **Definition:** distinct orders with at least one item that was not cancelled or
  returned. It is the denominator of `avg_order_value_sek`.
- **Pitfalls:** the same non-additivity across categories as `orders`.

### `avg_order_value_sek`: Average order value (SEK)
- **Definition:** `revenue_sek` divided by `net_orders`. Fully cancelled or returned orders
  are left out, so they don't pull the average down.
- **Pitfalls:** it's a ratio, so never average it across rows (for example, averaging
  monthly AOVs). Re-query at the grain you need. Split by category, it is the "average
  category spend per order that contains the category", not the average order size.

## Customer metrics (semantic model `customers`, on `dim_customers`)

Dimensions: `metric_time` (= first order date), `customer__country`,
`customer__traffic_source` (acquisition channel), `customer__signed_up_at`.
**They cannot be split by category or order status.** MetricFlow refuses the fan-out
join; say so instead of working around it.

### `new_customers`: New customers
- **Definition:** customers whose first order falls in the period.
- **Exclusions:** registered users who never ordered aren't counted.
- **Pitfalls:** "signups" is a different question, about `dim_customers.signed_up_at`;
  ask which one the user means.

### `repeat_customers`: Repeat customers
- **Definition:** customers with two or more lifetime orders, dated by their first order.

### `repeat_purchase_rate`: Repeat purchase rate
- **Definition:** of the customers whose first order was in the period, the share who have
  placed two or more orders up to today.
- **Pitfalls:** it's a cohort metric. Recent cohorts read lower because they've had less
  time to reorder; say this when you compare periods. It's a ratio, so don't average it
  across rows. Orders of any status count toward "two or more".

## Not available as metrics

Ask, or say clearly that the answer is a lookup and not a governed metric:
- product- or brand-level revenue (no product dimension yet): offer a category split
  instead;
- margin or cost, EUR or USD revenue, and sessions or conversion (sessions live in silver,
  which isn't exposed).
