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
    cast(id as bigint) as distribution_center_id,
    cast(name as string) as distribution_center_name,
    cast(latitude as {{ float_type() }}) as latitude,
    cast(longitude as {{ float_type() }}) as longitude,
    cast(distribution_center_geom as {{ geography_type() }}) as distribution_center_geom
from source
