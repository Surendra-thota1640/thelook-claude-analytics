with source as (
    select
        id,
        user_id,
        session_id,
        sequence_number,
        event_type,
        uri,
        browser,
        traffic_source,
        ip_address,
        city,
        state,
        postal_code,
        created_at
    from {{ source('thelook_ecommerce', 'events') }}
)

select
    cast(id as bigint) as event_id,
    cast(user_id as bigint) as user_id,
    cast(session_id as string) as session_id,
    cast(sequence_number as bigint) as sequence_number,
    cast(event_type as string) as event_type,
    cast(uri as string) as uri,
    cast(browser as string) as browser,
    cast(traffic_source as string) as traffic_source,
    cast(ip_address as string) as ip_address,
    cast(city as string) as city,
    cast(state as string) as state,
    cast(postal_code as string) as postal_code,
    cast(created_at as timestamp) as created_at
from source
