"""Tests for .claude/hooks/readonly_bq_mcp.py (read-only guard on the BigQuery MCP execute_sql tool)."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "readonly_bq_mcp.py"
_spec = importlib.util.spec_from_file_location("readonly_bq_mcp", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)


@pytest.mark.parametrize(
    "sql",
    [
        "select 1",
        "SELECT order_id FROM t LIMIT 100;",
        "with a as (select 1 as x) select x from a",
        "-- comment\n(select 1) union all (select 2)",
        "/* block */ select 'a; drop table x' as s",
        "select 1; select 2",
    ],
)
def test_read_only_sql_is_allowed(sql):
    assert hook.violation(sql) is None


@pytest.mark.parametrize(
    "sql, keyword",
    [
        ("delete from t where true", "DELETE"),
        ("select 1; drop table x", "DROP"),
        ("create or replace table x as select 1", "CREATE"),
        ("insert into t (a) values (1)", "INSERT"),
        ("merge t using s on true when matched then delete", "MERGE"),
        ("/* select */ truncate table t", "TRUNCATE"),
        ("declare x int64 default 1; select x", "DECLARE"),
        ("execute immediate 'select 1'", "EXECUTE"),
    ],
)
def test_writes_and_scripts_are_blocked(sql, keyword):
    assert hook.violation(sql) == keyword


def test_empty_sql_is_blocked():
    assert hook.violation("  -- nothing\n") == "empty SQL"


def test_main_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_input": {"sql": "select 1"}})))
    assert hook.main() == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_input": {"sql": "delete from t where true"}})))
    assert hook.main() == 2
    assert "read-only" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert hook.main() == 0
