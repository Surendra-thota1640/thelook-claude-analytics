{{ config(cluster_by=['country']) }}

-- Grain: one row per order. Revenue in USD (source currency) and converted to EUR/SEK
-- at the as-of FX rate (latest rate on or before the order date). "Net" excludes cancelled and returned items.

with items as (
    select
        order_id,
        user_id,
        order_status,
        order_created_at,
        order_date,
        country,
        is_cancelled_or_returned,
        sale_price_usd,
        sale_price_eur,
        sale_price_sek,
        fx_rate_date,
        usd_per_eur,
        sek_per_eur
    from {{ ref('int_orders_enriched') }}
)

select
    order_id,
    any_value(user_id) as customer_id,
    any_value(order_status) as order_status,
    any_value(order_created_at) as order_created_at,
    any_value(order_date) as order_date,
    any_value(country) as country,
    count(*) as item_count,
    countif(not is_cancelled_or_returned) as net_item_count,
    round(sum(sale_price_usd), 2) as gross_revenue_usd,
    round(sum(sale_price_eur), 2) as gross_revenue_eur,
    round(sum(sale_price_sek), 2) as gross_revenue_sek,
    round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_usd)), 0), 2) as net_revenue_usd,
    round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_eur)), 0), 2) as net_revenue_eur,
    round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_sek)), 0), 2) as net_revenue_sek,
    any_value(fx_rate_date) as fx_rate_date,
    any_value(usd_per_eur) as usd_per_eur,
    any_value(sek_per_eur) as sek_per_eur
from items
group by order_id
