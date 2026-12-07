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
        sum(case when event_type = 'home' then 1 else 0 end) as home_views,
        sum(case when event_type = 'department' then 1 else 0 end) as department_views,
        sum(case when event_type = 'product' then 1 else 0 end) as product_views,
        sum(case when event_type = 'cart' then 1 else 0 end) as cart_events,
        sum(case when event_type = 'purchase' then 1 else 0 end) as purchase_events,
        sum(case when event_type = 'cancel' then 1 else 0 end) as cancel_events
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
    {{ utc_date('aggregated.session_started_at') }} as session_date,
    {{ dbt.datediff(
        'aggregated.session_started_at', 'aggregated.session_ended_at', 'second'
    ) }} as session_duration_seconds,
    aggregated.cart_events > 0 as has_cart,
    aggregated.purchase_events > 0 as has_purchase
from aggregated
inner join first_event
    on aggregated.session_id = first_event.session_id
inner join last_event
    on aggregated.session_id = last_event.session_id
