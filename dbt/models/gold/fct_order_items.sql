{{ config(cluster_by=['country', 'category'], liquid_clustered_by=['country', 'category']) }}

-- Grain: one row per order item. Exists so revenue and order counts can be sliced by
-- product category exactly (an order can span several categories, so fct_orders cannot).
-- Amounts keep full precision so they sum to the order-level totals in fct_orders.

with items as (
    select
        order_item_id,
        order_id,
        user_id,
        product_id,
        order_status,
        item_status,
        order_created_at,
        order_date,
        country,
        category,
        department,
        brand,
        is_cancelled_or_returned,
        sale_price_usd,
        sale_price_eur,
        sale_price_sek,
        fx_rate_date
    from {{ ref('int_orders_enriched') }}
)

select
    order_item_id,
    order_id,
    user_id as customer_id,
    product_id,
    order_status,
    item_status,
    order_created_at,
    order_date,
    country,
    category,
    department,
    brand,
    is_cancelled_or_returned,
    sale_price_usd,
    sale_price_eur,
    sale_price_sek,
    fx_rate_date,
    if(is_cancelled_or_returned, 0, sale_price_usd) as net_sale_price_usd,
    if(is_cancelled_or_returned, 0, sale_price_eur) as net_sale_price_eur,
    if(is_cancelled_or_returned, 0, sale_price_sek) as net_sale_price_sek
from items
