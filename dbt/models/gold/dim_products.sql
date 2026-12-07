{{ config(cluster_by=['category'], liquid_clustered_by=['category']) }}

-- Grain: one row per product, with its fulfilling distribution center.

with products as (
    select
        product_id,
        product_name,
        brand,
        category,
        department,
        sku,
        cost,
        retail_price,
        distribution_center_id
    from {{ ref('stg_products') }}
),

distribution_centers as (
    select
        distribution_center_id,
        distribution_center_name
    from {{ ref('stg_distribution_centers') }}
)

select
    products.product_id,
    products.product_name,
    products.brand,
    products.category,
    products.department,
    products.sku,
    products.distribution_center_id,
    distribution_centers.distribution_center_name,
    cast(round(cast(products.cost as {{ decimal_type(38, 9) }}), 2) as {{ decimal_type(29, 2) }}) as cost_usd,
    cast(
        round(cast(products.retail_price as {{ decimal_type(38, 9) }}), 2) as {{ decimal_type(29, 2) }}
    ) as retail_price_usd
from products
left join distribution_centers
    on products.distribution_center_id = distribution_centers.distribution_center_id
