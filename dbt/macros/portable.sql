{#- Cross-warehouse helpers (ADR 0004). One dbt project runs on BigQuery and Databricks;
    these return the spelling each warehouse needs, so models never branch on target.type.
    Plain ANSI spellings (bigint, string, boolean, date, timestamp) already work on both
    and need no macro. -#}

{#- Fixed-point type for CAST. BigQuery forbids parameterized types in CAST, and its NUMERIC
    is always (38, 9) in practice. Databricks' bare DECIMAL is (10, 0), which would silently
    truncate, so it always gets explicit precision and scale. -#}
{% macro decimal_type(precision=38, scale=9) -%}
    {%- if target.type == 'bigquery' -%}numeric
    {%- else -%}decimal({{ precision }}, {{ scale }})
    {%- endif -%}
{%- endmacro %}

{% macro float_type() -%}
    {%- if target.type == 'bigquery' -%}float64
    {%- else -%}double
    {%- endif -%}
{%- endmacro %}

{#- Databricks has no GEOGRAPHY in staging here; the mirror lands points as WKT strings. -#}
{% macro geography_type() -%}
    {%- if target.type == 'bigquery' -%}geography
    {%- else -%}string
    {%- endif -%}
{%- endmacro %}

{#- UTC calendar date of a timestamp. BigQuery's DATE(ts) is always UTC; Spark converts with
    the session time zone, so shift to UTC wall-clock time first. -#}
{% macro utc_date(column) -%}
    {%- if target.type == 'bigquery' -%}date({{ column }})
    {%- else -%}to_date(to_utc_timestamp({{ column }}, current_timezone()))
    {%- endif -%}
{%- endmacro %}

{#- amount / divisor [* multiplier], rounded to 9 decimals after each step, the same way
    on both warehouses. BigQuery NUMERIC rounds every result to 9 decimals. Spark would
    otherwise keep only 6 decimals when dividing two decimal(38, 9) values, so the operands
    are narrowed to (18, 9) first; that leaves room for 20 decimals before rounding. -#}
{% macro fx_convert(amount, divisor, multiplier=none) -%}
    {%- set narrow = decimal_type(18, 9) -%}
    {%- set wide = decimal_type(38, 9) -%}
    {%- set step = 'cast(cast(' ~ amount ~ ' as ' ~ narrow ~ ') / cast(' ~ divisor ~ ' as ' ~ narrow ~ ') as ' ~ wide ~ ')' -%}
    {%- if multiplier is none -%}{{ step }}
    {%- else -%}cast(cast({{ step }} as {{ narrow }}) * cast({{ multiplier }} as {{ narrow }}) as {{ wide }})
    {%- endif -%}
{%- endmacro %}
