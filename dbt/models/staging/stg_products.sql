with source as (
    select
        id,
        name,
        brand,
        category,
        department,
        sku,
        cost,
        retail_price,
        distribution_center_id
    from {{ source('thelook_ecommerce', 'products') }}
)

select
    cast(id as bigint) as product_id,
    cast(name as string) as product_name,
    cast(brand as string) as brand,
    cast(category as string) as category,
    cast(department as string) as department,
    cast(sku as string) as sku,
    cast(cost as {{ float_type() }}) as cost,
    cast(retail_price as {{ float_type() }}) as retail_price,
    cast(distribution_center_id as bigint) as distribution_center_id
from source
