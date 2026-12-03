-- fct_orders must keep every order and every item. int_orders_enriched inner-joins products
-- and users, so a missing product or user would silently drop items (and revenue) without
-- any null to catch. Compares against the item rows in staging. Passes when empty.

with source_items as (
    select
        order_id,
        count(*) as source_item_count
    from {{ ref('stg_order_items') }}
    group by order_id
),

source_orders as (
    select
        stg_orders.order_id,
        coalesce(source_items.source_item_count, 0) as source_item_count
    from {{ ref('stg_orders') }} as stg_orders
    left join source_items
        on stg_orders.order_id = source_items.order_id
),

fct as (
    select
        order_id,
        item_count
    from {{ ref('fct_orders') }}
)

select
    coalesce(source_orders.order_id, fct.order_id) as order_id,
    source_orders.source_item_count,
    fct.item_count
from source_orders
full outer join fct
    on source_orders.order_id = fct.order_id
where
    source_orders.order_id is null
    or fct.order_id is null
    or source_orders.source_item_count != fct.item_count
