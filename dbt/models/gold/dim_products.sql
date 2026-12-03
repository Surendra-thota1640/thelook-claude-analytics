{{ config(cluster_by=['category']) }}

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
    round(cast(products.cost as numeric), 2) as cost_usd,
    round(cast(products.retail_price as numeric), 2) as retail_price_usd
from products
left join distribution_centers
    on products.distribution_center_id = distribution_centers.distribution_center_id
