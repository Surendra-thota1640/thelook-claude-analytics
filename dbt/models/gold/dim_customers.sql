{{ config(cluster_by=['country'], liquid_clustered_by=['country']) }}

-- Grain: one row per registered user (customer), with lifetime order metrics.

with users as (
    select
        user_id,
        first_name,
        last_name,
        email,
        age,
        gender,
        street_address,
        postal_code,
        city,
        state,
        {{ normalize_country('country') }} as country,
        latitude,
        longitude,
        traffic_source,
        created_at
    from {{ ref('stg_users') }}
),

order_items as (
    select
        user_id,
        order_id,
        order_date,
        is_cancelled_or_returned,
        sale_price_usd,
        sale_price_eur,
        sale_price_sek
    from {{ ref('int_orders_enriched') }}
),

lifetime as (
    select
        user_id,
        min(order_date) as first_order_date,
        max(order_date) as last_order_date,
        count(distinct order_id) as lifetime_orders,
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_usd)), 0), 2) as lifetime_net_revenue_usd,
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_eur)), 0), 2) as lifetime_net_revenue_eur,
        round(coalesce(sum(if(is_cancelled_or_returned, null, sale_price_sek)), 0), 2) as lifetime_net_revenue_sek
    from order_items
    group by user_id
)

select
    users.user_id as customer_id,
    users.first_name,
    users.last_name,
    users.email,
    users.age,
    users.gender,
    users.street_address,
    users.postal_code,
    users.city,
    users.state,
    users.country,
    users.latitude,
    users.longitude,
    users.traffic_source as acquisition_source,
    users.created_at as signed_up_at,
    lifetime.first_order_date,
    lifetime.last_order_date,
    coalesce(lifetime.lifetime_orders, 0) as lifetime_orders,
    cast(coalesce(lifetime.lifetime_net_revenue_usd, 0) as {{ decimal_type(29, 2) }}) as lifetime_net_revenue_usd,
    cast(coalesce(lifetime.lifetime_net_revenue_eur, 0) as {{ decimal_type(29, 2) }}) as lifetime_net_revenue_eur,
    cast(coalesce(lifetime.lifetime_net_revenue_sek, 0) as {{ decimal_type(29, 2) }}) as lifetime_net_revenue_sek,
    lifetime.user_id is not null as has_ordered
from users
left join lifetime
    on users.user_id = lifetime.user_id
