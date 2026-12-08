from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_SPEC = importlib.util.spec_from_file_location("dbx_sql", Path(__file__).parents[1] / "dbx_sql.py")
dbx_sql = importlib.util.module_from_spec(_SPEC)
sys.modules["dbx_sql"] = dbx_sql
_SPEC.loader.exec_module(dbx_sql)

GOLD = "workspace.thelook_dev_gold"
PLAN = (
    "== Optimized Logical Plan ==\n"
    f"Relation {GOLD}.fct_orders[order_id#1] parquet, Statistics(sizeInBytes=5.0 MiB, ColumnStat: N/A)\n"
)


@pytest.mark.parametrize(
    "sql",
    [
        f"select order_id from {GOLD}.fct_orders limit 100",
        f"with t as (select order_id from {GOLD}.fct_orders) select order_id from t",
        "select metric_time__month, measure(revenue_sek) "
        "from workspace.thelook_dev_metrics.mv_order_items group by all",
        f"select order_id from {GOLD}.fct_orders union all select order_id from {GOLD}.fct_orders",
    ],
)
def test_allows_read_only_queries_on_gold_and_metric_views(sql: str) -> None:
    dbx_sql.check_sql(sql, "workspace")


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        (f"DROP TABLE {GOLD}.fct_orders", "only queries"),
        (f"DELETE FROM {GOLD}.fct_orders WHERE true", "only queries"),
        (f"INSERT INTO {GOLD}.fct_orders SELECT order_id FROM {GOLD}.fct_orders", "only queries"),
        (f"CREATE TABLE {GOLD}.x AS SELECT 1 AS a", "only queries"),
        (f"select order_id from {GOLD}.fct_orders; DROP TABLE {GOLD}.fct_orders", "exactly one statement"),
        ("select email from workspace.thelook_dev_staging.stg_users", "not allowed"),
        ("select id from samples.tpch.orders", "not allowed"),
        ("select order_id from fct_orders", "not allowed"),  # unqualified
    ],
)
def test_refuses_writes_other_schemas_and_unqualified_tables(sql: str, reason: str) -> None:
    with pytest.raises(dbx_sql.RefusedError, match=reason):
        dbx_sql.check_sql(sql, "workspace")


def _run(monkeypatch: pytest.MonkeyPatch, sql: str, target: str = "dbx", extra: tuple[str, ...] = ()):
    monkeypatch.setenv("DBT_TARGET", target)
    monkeypatch.setattr("sys.stdin", io.StringIO(sql))
    dbx = MagicMock()
    dbx.query.side_effect = [(["plan"], [[PLAN]]), (["order_id"], [["1"], ["2"]])]
    return dbx_sql.main(["-", *extra], dbx=dbx), dbx


def test_runs_after_cost_guard_with_row_limit(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    code, dbx = _run(monkeypatch, f"select order_id from {GOLD}.fct_orders;")
    assert code == dbx_sql.EXIT_OK
    assert dbx.query.call_args_list[0].args[0].startswith("EXPLAIN COST select order_id")
    assert dbx.query.call_args_list[1].kwargs == {"row_limit": 100}
    assert "(2 rows; estimated 5.24 MB read)" in capsys.readouterr().out


def test_over_budget_is_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    code, dbx = _run(monkeypatch, f"select order_id from {GOLD}.fct_orders", extra=("--max-bytes", "1000"))
    assert code == dbx_sql.EXIT_OVER_BUDGET
    assert dbx.query.call_count == 1  # only EXPLAIN COST


def test_refusals_never_touch_the_warehouse(monkeypatch: pytest.MonkeyPatch) -> None:
    code, dbx = _run(monkeypatch, f"select order_id from {GOLD}.fct_orders", target="dev")
    assert code == dbx_sql.EXIT_REFUSED
    dbx.query.assert_not_called()
    code, dbx = _run(monkeypatch, f"DELETE FROM {GOLD}.fct_orders WHERE true")
    assert code == dbx_sql.EXIT_REFUSED
    dbx.query.assert_not_called()
