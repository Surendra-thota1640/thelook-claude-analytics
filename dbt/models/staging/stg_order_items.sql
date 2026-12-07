with source as (
    select
        id,
        order_id,
        user_id,
        product_id,
        inventory_item_id,
        status,
        created_at,
        shipped_at,
        delivered_at,
        returned_at,
        sale_price
    from {{ source('thelook_ecommerce', 'order_items') }}
)

select
    cast(id as bigint) as order_item_id,
    cast(order_id as bigint) as order_id,
    cast(user_id as bigint) as user_id,
    cast(product_id as bigint) as product_id,
    cast(inventory_item_id as bigint) as inventory_item_id,
    cast(status as string) as status,
    cast(created_at as timestamp) as created_at,
    cast(shipped_at as timestamp) as shipped_at,
    cast(delivered_at as timestamp) as delivered_at,
    cast(returned_at as timestamp) as returned_at,
    cast(sale_price as {{ float_type() }}) as sale_price
from source
