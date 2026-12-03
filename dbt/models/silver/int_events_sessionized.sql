-- Grain: one row per web session (session_id), rolled up from clickstream events.
-- Session attributes (landing page, traffic source, browser, location) come from the
-- first event in the session; the exit page comes from the last.

with events as (
    select
        event_id,
        session_id,
        user_id,
        sequence_number,
        event_type,
        uri,
        browser,
        traffic_source,
        city,
        state,
        created_at
    from {{ ref('stg_events') }}
),

ordered as (
    select
        session_id,
        user_id,
        event_type,
        uri,
        browser,
        traffic_source,
        city,
        state,
        created_at,
        row_number() over (partition by session_id order by sequence_number, created_at, event_id) as event_rank,
        row_number() over (
            partition by session_id order by sequence_number desc, created_at desc, event_id desc
        ) as event_rank_desc
    from events
),

aggregated as (
    select
        session_id,
        max(user_id) as user_id,
        min(created_at) as session_started_at,
        max(created_at) as session_ended_at,
        count(*) as event_count,
        countif(event_type = 'home') as home_views,
        countif(event_type = 'department') as department_views,
        countif(event_type = 'product') as product_views,
        countif(event_type = 'cart') as cart_events,
        countif(event_type = 'purchase') as purchase_events,
        countif(event_type = 'cancel') as cancel_events
    from ordered
    group by session_id
),

first_event as (
    select
        session_id,
        event_type as landing_event_type,
        uri as landing_uri,
        browser,
        traffic_source,
        city,
        state
    from ordered
    where event_rank = 1
),

last_event as (
    select
        session_id,
        event_type as exit_event_type,
        uri as exit_uri
    from ordered
    where event_rank_desc = 1
)

select
    aggregated.session_id,
    aggregated.user_id,
    aggregated.session_started_at,
    aggregated.session_ended_at,
    aggregated.event_count,
    aggregated.home_views,
    aggregated.department_views,
    aggregated.product_views,
    aggregated.cart_events,
    aggregated.purchase_events,
    aggregated.cancel_events,
    first_event.landing_event_type,
    first_event.landing_uri,
    last_event.exit_event_type,
    last_event.exit_uri,
    first_event.browser,
    first_event.traffic_source,
    first_event.city,
    first_event.state,
    aggregated.user_id is not null as is_identified_user,
    date(aggregated.session_started_at) as session_date,
    timestamp_diff(aggregated.session_ended_at, aggregated.session_started_at, second) as session_duration_seconds,
    aggregated.cart_events > 0 as has_cart,
    aggregated.purchase_events > 0 as has_purchase
from aggregated
inner join first_event
    on aggregated.session_id = first_event.session_id
inner join last_event
    on aggregated.session_id = last_event.session_id
