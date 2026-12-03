-- Daily time spine required by MetricFlow. Covers the thelook order history (from 2019)
-- with headroom; MetricFlow uses it for cumulative metrics and to fill time gaps.

with days as (
    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('2018-01-01' as date)",
        end_date="cast('2031-01-01' as date)"
    ) }}
)

select cast(date_day as date) as date_day
from days
