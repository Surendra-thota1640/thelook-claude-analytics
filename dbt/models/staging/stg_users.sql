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
        city,
        country,
        zip,
        latitude,
        longitude,
        traffic_source,
        created_at
    from {{ source('thelook_ecommerce', 'users') }}
)

select
    id as user_id,
    first_name,
    last_name,
    email,
    age,
    gender,
    state,
    street_address,
    city,
    country,
    zip,
    latitude,
    longitude,
    traffic_source,
    created_at
from source
