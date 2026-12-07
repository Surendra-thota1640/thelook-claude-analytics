with source as (
    select
        id,
        first_name,
        last_name,
        email,
        age,
        gender,
        state,
        street_address,
        postal_code,
        city,
        country,
        latitude,
        longitude,
        traffic_source,
        created_at,
        user_geom
    from {{ source('thelook_ecommerce', 'users') }}
)

select
    cast(id as bigint) as user_id,
    cast(first_name as string) as first_name,
    cast(last_name as string) as last_name,
    cast(email as string) as email,
    cast(age as bigint) as age,
    cast(gender as string) as gender,
    cast(state as string) as state,
    cast(street_address as string) as street_address,
    cast(postal_code as string) as postal_code,
    cast(city as string) as city,
    cast(country as string) as country,
    cast(latitude as {{ float_type() }}) as latitude,
    cast(longitude as {{ float_type() }}) as longitude,
    cast(traffic_source as string) as traffic_source,
    cast(created_at as timestamp) as created_at,
    cast(user_geom as {{ geography_type() }}) as user_geom
from source
