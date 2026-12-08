# Gold marts (the only tables to query)

Location by warehouse (`DBT_TARGET`, see SKILL.md): BigQuery
`intricate-ward-516615-q8.thelook_dev_gold` (location US), Databricks
`workspace.thelook_dev_gold`. Table and column names are the same on both. Generated from
`dbt/models/gold/_gold.yml`; contracts are enforced, so names and types below are exact.
If this file and the YAML disagree, the YAML wins.

Never query `thelook_dev_staging`, `thelook_dev_silver`, `thelook_bronze` or
`bigquery-public-data.thelook_ecommerce` to answer business questions.

Tables are **clustered, not partitioned**: a date filter does not reduce bytes scanned in
a dry-run estimate. To keep queries cheap, select fewer columns.

| Table | Grain | Clustered by | Use for |
|---|---|---|---|
| `fct_orders` | One row per order | country | Order-level questions: order lists, status, per-order revenue in USD/EUR/SEK. |
| `fct_order_items` | One row per order item | country, category | Anything by product category/department/brand. Unrounded amounts. |
| `fct_daily_sales` | One row per sales_date × country × category | country, category | Pre-aggregated daily trends. `order_count` is NOT additive across categories. |
| `dim_customers` | One row per registered user (customer) | country | Customer attributes + lifetime metrics. Includes users who never ordered. |
| `dim_products` | One row per product | category | Product attributes and distribution center. |

## `fct_orders`

**Grain:** one row per order. **Clustered by:** country. **Primary key:** `order_id`.

| Column | Type | Description |
|---|---|---|
| `order_id` | int64 | Primary key: unique identifier of the order. |
| `customer_id` | int64 | Customer who placed the order. FK to dim_customers. |
| `order_status` | string | Order status: Processing, Shipped, Complete, Cancelled or Returned. |
| `order_created_at` | timestamp | Timestamp (UTC) the order was placed. |
| `order_date` | date | UTC date the order was placed; the date used to pick FX rates. |
| `country` | string | Customer country (English name). Cluster key. |
| `item_count` | int64 | Number of items in the order, all statuses. |
| `net_item_count` | int64 | Number of items excluding cancelled and returned. |
| `gross_revenue_usd` | numeric(29, 2) | Sum of item sale prices in USD, all statuses. |
| `gross_revenue_eur` | numeric(29, 2) | gross_revenue_usd converted to EUR at the order-date rate. |
| `gross_revenue_sek` | numeric(29, 2) | gross_revenue_usd converted to SEK at the order-date rate. |
| `net_revenue_usd` | numeric(29, 2) | Sum of item sale prices in USD excluding cancelled and returned items. |
| `net_revenue_eur` | numeric(29, 2) | net_revenue_usd converted to EUR at the order-date rate. |
| `net_revenue_sek` | numeric(29, 2) | net_revenue_usd converted to SEK at the order-date rate. |
| `fx_rate_date` | date | Date of the ECB reference rates used for conversion. |
| `usd_per_eur` | numeric(38, 9) | USD per 1 EUR on fx_rate_date. |
| `sek_per_eur` | numeric(38, 9) | SEK per 1 EUR on fx_rate_date. |

## `fct_order_items`

**Grain:** one row per order item. **Clustered by:** country, category. **Primary key:** `order_item_id`.

| Column | Type | Description |
|---|---|---|
| `order_item_id` | int64 | Primary key: unique identifier of the order item. |
| `order_id` | int64 | Parent order. FK to fct_orders. |
| `customer_id` | int64 | Customer who placed the order. FK to dim_customers. |
| `product_id` | int64 | Product sold. FK to dim_products. |
| `order_status` | string | Status of the parent order. |
| `item_status` | string | Item status: Processing, Shipped, Complete, Cancelled or Returned. |
| `order_created_at` | timestamp | Timestamp (UTC) the parent order was placed. |
| `order_date` | date | UTC date the parent order was placed; the date used to pick FX rates. |
| `country` | string | Customer country (English name). Cluster key. |
| `category` | string | Product category. Cluster key. |
| `department` | string | Product department: Men or Women. |
| `brand` | string | Product brand; can be null in source. |
| `is_cancelled_or_returned` | bool | True when the item was cancelled or returned (excluded from net amounts). |
| `sale_price_usd` | numeric(38, 9) | Item sale price in USD (source currency). |
| `sale_price_eur` | numeric(38, 9) | Sale price in EUR at the as-of FX rate for order_date. |
| `sale_price_sek` | numeric(38, 9) | Sale price in SEK at the as-of FX rate for order_date. |
| `fx_rate_date` | date | Date of the ECB reference rates used for conversion. |
| `net_sale_price_usd` | numeric(38, 9) | sale_price_usd, or 0 when the item was cancelled or returned. |
| `net_sale_price_eur` | numeric(38, 9) | sale_price_eur, or 0 when the item was cancelled or returned. |
| `net_sale_price_sek` | numeric(38, 9) | sale_price_sek, or 0 when the item was cancelled or returned. Backs the revenue_sek metric. |

## `fct_daily_sales`

**Grain:** one row per sales_date × country × category. **Clustered by:** country, category. **Key:** `sales_date, country, category` (unique together).

| Column | Type | Description |
|---|---|---|
| `sales_date` | date | UTC date the orders were placed. |
| `country` | string | Customer country (English name). Cluster key. |
| `category` | string | Product category. Cluster key. Matches dim_products.category. |
| `order_count` | int64 | Distinct orders containing at least one item in this category. |
| `items_ordered` | int64 | Items ordered, all statuses. |
| `net_items_sold` | int64 | Items ordered excluding cancelled and returned. |
| `items_cancelled` | int64 | Items with status Cancelled. |
| `items_returned` | int64 | Items with status Returned. |
| `gross_revenue_usd` | numeric(29, 2) | Sum of item sale prices in USD, all statuses. |
| `net_revenue_usd` | numeric(29, 2) | Sum of item sale prices in USD excluding cancelled and returned items. |
| `net_revenue_eur` | numeric(29, 2) | Net revenue converted to EUR at each order's order-date rate. |
| `net_revenue_sek` | numeric(29, 2) | Net revenue converted to SEK at each order's order-date rate. |
| `net_cost_usd` | numeric(29, 2) | Product cost in USD of the net items sold. |
| `net_gross_margin_usd` | numeric(29, 2) | net_revenue_usd minus net_cost_usd. |

## `dim_customers`

**Grain:** one row per registered user (customer). **Clustered by:** country. **Primary key:** `customer_id`.

| Column | Type | Description |
|---|---|---|
| `customer_id` | int64 | Primary key: thelook user id. |
| `first_name` | string | Customer first name. |
| `last_name` | string | Customer last name. |
| `email` | string | Customer email address (synthetic data). |
| `age` | int64 | Customer age in years. |
| `gender` | string | Customer gender: M or F. |
| `street_address` | string | Street address. |
| `postal_code` | string | Postal code. |
| `city` | string | City. |
| `state` | string | State or province. |
| `country` | string | Country, normalized to English names. Cluster key. |
| `latitude` | float64 | Latitude of the address. |
| `longitude` | float64 | Longitude of the address. |
| `acquisition_source` | string | Channel the customer signed up through. |
| `signed_up_at` | timestamp | Timestamp the account was created. |
| `first_order_date` | date | Date of the customer's first order; null if never ordered. |
| `last_order_date` | date | Date of the customer's most recent order; null if never ordered. |
| `lifetime_orders` | int64 | Number of orders placed, all statuses. |
| `lifetime_net_revenue_usd` | numeric(29, 2) | Lifetime net revenue in USD (excludes cancelled and returned items). |
| `lifetime_net_revenue_eur` | numeric(29, 2) | Lifetime net revenue in EUR, each item converted at its order-date rate. |
| `lifetime_net_revenue_sek` | numeric(29, 2) | Lifetime net revenue in SEK, each item converted at its order-date rate. |
| `has_ordered` | bool | True if the customer has placed at least one order. |

## `dim_products`

**Grain:** one row per product. **Clustered by:** category. **Primary key:** `product_id`.

| Column | Type | Description |
|---|---|---|
| `product_id` | int64 | Primary key: thelook product id. |
| `product_name` | string | Product name; can be null in source. |
| `brand` | string | Brand; can be null in source. |
| `category` | string | Product category. Cluster key. |
| `department` | string | Department: Men or Women. |
| `sku` | string | Stock keeping unit. |
| `cost_usd` | numeric(29, 2) | Unit cost in USD, rounded to cents. |
| `retail_price_usd` | numeric(29, 2) | List price in USD, rounded to cents. |
| `distribution_center_id` | int64 | Distribution center that stocks the product. FK to stg_distribution_centers. |
| `distribution_center_name` | string | Distribution center name (city, state). |
