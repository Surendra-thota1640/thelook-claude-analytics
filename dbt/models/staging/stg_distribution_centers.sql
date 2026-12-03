with source as (
    select
        id,
        name,
        latitude,
        longitude,
        distribution_center_geom
    from {{ source('thelook_ecommerce', 'distribution_centers') }}
)

select
    cast(id as int64) as distribution_center_id,
    cast(name as string) as distribution_center_name,
    cast(latitude as float64) as latitude,
    cast(longitude as float64) as longitude,
    cast(distribution_center_geom as geography) as distribution_center_geom
from source
