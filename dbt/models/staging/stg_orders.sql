with source as (
    select
        order_id,
        user_id,
        status,
        gender,
        created_at,
        returned_at,
        shipped_at,
        delivered_at,
        num_of_item
    from {{ source('thelook_ecommerce', 'orders') }}
)

select
    cast(order_id as bigint) as order_id,
    cast(user_id as bigint) as user_id,
    cast(status as string) as status,
    cast(gender as string) as gender,
    cast(created_at as timestamp) as created_at,
    cast(returned_at as timestamp) as returned_at,
    cast(shipped_at as timestamp) as shipped_at,
    cast(delivered_at as timestamp) as delivered_at,
    cast(num_of_item as bigint) as num_of_item
from source
