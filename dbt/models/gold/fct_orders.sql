{{ config(cluster_by=['country'], liquid_clustered_by=['country']) }}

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

-- Order-level attributes are grouped on (not any_value) so that if upstream ever gave one
-- order two values, the order would appear twice and the unique test on order_id fails.
select
    order_id,
    user_id as customer_id,
    order_status,
    order_created_at,
    order_date,
    country,
    fx_rate_date,
    usd_per_eur,
    sek_per_eur,
    count(*) as item_count,
    sum(case when not is_cancelled_or_returned then 1 else 0 end) as net_item_count,
    cast(round(sum(sale_price_usd), 2) as {{ decimal_type(29, 2) }}) as gross_revenue_usd,
    cast(round(sum(sale_price_eur), 2) as {{ decimal_type(29, 2) }}) as gross_revenue_eur,
    cast(round(sum(sale_price_sek), 2) as {{ decimal_type(29, 2) }}) as gross_revenue_sek,
    cast(
        round(sum(if(is_cancelled_or_returned, 0, sale_price_usd)), 2) as {{ decimal_type(29, 2) }}
    ) as net_revenue_usd,
    cast(
        round(sum(if(is_cancelled_or_returned, 0, sale_price_eur)), 2) as {{ decimal_type(29, 2) }}
    ) as net_revenue_eur,
    cast(round(sum(if(is_cancelled_or_returned, 0, sale_price_sek)), 2) as {{ decimal_type(29, 2) }}) as net_revenue_sek
from items
group by
    order_id,
    user_id,
    order_status,
    order_created_at,
    order_date,
    country,
    fx_rate_date,
    usd_per_eur,
    sek_per_eur
