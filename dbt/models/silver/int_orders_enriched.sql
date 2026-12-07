-- Grain: one row per order item, enriched with order, product and customer attributes
-- and with sale price converted from USD to EUR and SEK.
--
-- FX rule (as-of join): use the latest EUR-based rate published on or before the order
-- date. There is no fallback: fx_loader backfills rates from before the earliest order, so
-- a missing rate is a data gap and surfaces as null (caught by not_null tests/contracts).

with orders as (
    select
        order_id,
        status,
        created_at,
        shipped_at,
        delivered_at,
        returned_at
    from {{ ref('stg_orders') }}
),

order_items as (
    select
        order_item_id,
        order_id,
        user_id,
        product_id,
        inventory_item_id,
        status,
        shipped_at,
        delivered_at,
        returned_at,
        sale_price
    from {{ ref('stg_order_items') }}
),

products as (
    select
        product_id,
        product_name,
        brand,
        category,
        department,
        cost,
        retail_price,
        distribution_center_id
    from {{ ref('stg_products') }}
),

users as (
    select
        user_id,
        {{ normalize_country('country') }} as country,
        state,
        city
    from {{ ref('stg_users') }}
),

-- One row per FX date with both quotes needed to convert USD -> EUR -> SEK.
fx_daily as (
    select
        rate_date,
        max(if(quote_currency = 'USD', rate, null)) as usd_per_eur,
        max(if(quote_currency = 'SEK', rate, null)) as sek_per_eur
    from {{ ref('stg_fx_rates') }}
    where base_currency = 'EUR'
    group by rate_date
    having
        max(if(quote_currency = 'USD', rate, null)) is not null
        and max(if(quote_currency = 'SEK', rate, null)) is not null
),

order_dates as (
    select distinct {{ utc_date('created_at') }} as order_date
    from orders
),

fx_for_order_date as (
    select
        order_dates.order_date,
        fx_daily.rate_date as fx_rate_date,
        fx_daily.usd_per_eur,
        fx_daily.sek_per_eur
    from order_dates
    left join fx_daily
        on order_dates.order_date >= fx_daily.rate_date
    qualify row_number() over (partition by order_dates.order_date order by fx_daily.rate_date desc) = 1
),

joined as (
    select
        order_items.order_item_id,
        order_items.order_id,
        order_items.user_id,
        order_items.product_id,
        order_items.inventory_item_id,
        orders.status as order_status,
        order_items.status as item_status,
        orders.created_at as order_created_at,
        order_items.shipped_at as item_shipped_at,
        order_items.delivered_at as item_delivered_at,
        order_items.returned_at as item_returned_at,
        products.product_name,
        products.brand,
        products.category,
        products.department,
        products.distribution_center_id,
        users.country,
        users.state,
        users.city,
        cast(order_items.sale_price as {{ decimal_type(38, 9) }}) as sale_price_usd,
        cast(products.cost as {{ decimal_type(38, 9) }}) as product_cost_usd,
        cast(products.retail_price as {{ decimal_type(38, 9) }}) as retail_price_usd,
        {{ utc_date('orders.created_at') }} as order_date,
        coalesce(order_items.status in ('Cancelled', 'Returned'), false) as is_cancelled_or_returned
    from order_items
    inner join orders
        on order_items.order_id = orders.order_id
    inner join products
        on order_items.product_id = products.product_id
    inner join users
        on order_items.user_id = users.user_id
)

select
    joined.order_item_id,
    joined.order_id,
    joined.user_id,
    joined.product_id,
    joined.inventory_item_id,
    joined.order_status,
    joined.item_status,
    joined.order_created_at,
    joined.order_date,
    joined.item_shipped_at,
    joined.item_delivered_at,
    joined.item_returned_at,
    joined.product_name,
    joined.brand,
    joined.category,
    joined.department,
    joined.distribution_center_id,
    joined.country,
    joined.state,
    joined.city,
    joined.is_cancelled_or_returned,
    joined.sale_price_usd,
    joined.product_cost_usd,
    joined.retail_price_usd,
    fx.fx_rate_date,
    fx.usd_per_eur,
    fx.sek_per_eur,
    {{ fx_convert('joined.sale_price_usd', 'fx.usd_per_eur') }} as sale_price_eur,
    {{ fx_convert('joined.sale_price_usd', 'fx.usd_per_eur', 'fx.sek_per_eur') }} as sale_price_sek
from joined
left join fx_for_order_date as fx
    on joined.order_date = fx.order_date
