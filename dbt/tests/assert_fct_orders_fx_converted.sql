-- Every order must have revenue converted to both EUR and SEK, from an FX rate dated on or
-- before the order (as-of join, no fallback) and at most 5 days older than the order.
-- ECB skips weekends and TARGET holidays (longest gap: 4 days over Easter), so a bigger gap
-- means fx_rates_raw is stale: run `make ingest`. Returns offending orders; passes when empty.
select
    order_id,
    order_date,
    fx_rate_date,
    gross_revenue_eur,
    gross_revenue_sek,
    net_revenue_eur,
    net_revenue_sek
from {{ ref('fct_orders') }}
where
    gross_revenue_eur is null
    or gross_revenue_sek is null
    or net_revenue_eur is null
    or net_revenue_sek is null
    or fx_rate_date is null
    or fx_rate_date > order_date
    or {{ dbt.datediff('fx_rate_date', 'order_date', 'day') }} > 5
