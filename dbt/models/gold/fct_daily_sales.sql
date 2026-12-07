{{ config(cluster_by=['country', 'category'], liquid_clustered_by=['country', 'category']) }}

-- Grain: one row per order date x customer country x product category.

with items as (
    select
        order_id,
        order_date,
        country,
        category,
        is_cancelled_or_returned,
        item_status,
        sale_price_usd,
        sale_price_eur,
        sale_price_sek,
        product_cost_usd
    from {{ ref('int_orders_enriched') }}
)

select
    order_date as sales_date,
    country,
    category,
    count(distinct order_id) as order_count,
    count(*) as items_ordered,
    sum(case when not is_cancelled_or_returned then 1 else 0 end) as net_items_sold,
    sum(case when item_status = 'Cancelled' then 1 else 0 end) as items_cancelled,
    sum(case when item_status = 'Returned' then 1 else 0 end) as items_returned,
    cast(round(sum(sale_price_usd), 2) as {{ decimal_type(29, 2) }}) as gross_revenue_usd,
    cast(
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_usd)), 0), 2) as {{ decimal_type(29, 2) }}
    ) as net_revenue_usd,
    cast(
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_eur)), 0), 2) as {{ decimal_type(29, 2) }}
    ) as net_revenue_eur,
    cast(
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_sek)), 0), 2) as {{ decimal_type(29, 2) }}
    ) as net_revenue_sek,
    cast(
        round(coalesce(sum(if(is_cancelled_or_returned, null, product_cost_usd)), 0), 2) as {{ decimal_type(29, 2) }}
    ) as net_cost_usd,
    cast(round(
        coalesce(sum(if(is_cancelled_or_returned, null, sale_price_usd - product_cost_usd)), 0), 2
    ) as {{ decimal_type(29, 2) }}) as net_gross_margin_usd
from items
group by order_date, country, category
