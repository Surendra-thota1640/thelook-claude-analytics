with source as (
    select
        rate_date,
        base,
        currency,
        rate,
        loaded_at
    from {{ source('thelook_bronze', 'fx_rates_raw') }}
)

select
    cast(rate_date as date) as rate_date,
    cast(base as string) as base_currency,
    cast(currency as string) as quote_currency,
    cast(rate as {{ decimal_type(38, 9) }}) as rate,
    cast(loaded_at as timestamp) as loaded_at
from source
