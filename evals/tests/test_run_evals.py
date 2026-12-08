"""Unit tests for evals/run_evals.py (no BigQuery or Claude calls)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_evals", EVALS / "run_evals.py")
run_evals = importlib.util.module_from_spec(_spec)
sys.modules["run_evals"] = run_evals  # dataclasses look the module up
_spec.loader.exec_module(run_evals)


@pytest.mark.parametrize(
    "raw, expected",
    [
        (1234.5, 1234.5),
        (42, 42.0),
        ("1,234.56", 1234.56),
        ("16 854 636.67 SEK", 16854636.67),
        ("43.1%", 43.1),
        ("+12.5 %", 12.5),
        ("-3.2", -3.2),
        ("no number", None),
        (True, None),
    ],
)
def test_parse_number(raw, expected):
    assert run_evals.parse_number(raw) == expected


@pytest.mark.parametrize(
    "answer_type, expected, actual, ok",
    [
        ("number", 1000.0, 1009.9, True),  # within 1%
        ("number", 1000.0, 990.0, True),  # exactly 1%
        ("number", 1000.0, 1011, False),
        ("number", 45.3, "45.30%", True),
        ("number", 45.3, 0.453, False),  # fraction instead of percent
        ("number", 0, 0.001, True),
        ("number", 100.0, None, False),
        ("id", 61063, "61063", True),
        ("id", 61063, 61064, False),  # ids are exact
        ("text", "China", " china ", True),
        ("text", "Outerwear & Coats", "Outerwear & Coats.", True),
        ("text", "2025-12", "2025-11", False),
    ],
)
def test_is_correct(answer_type, expected, actual, ok):
    assert run_evals.is_correct(answer_type, expected, actual) is ok


def test_extract_answer_prefers_structured_output():
    payload = {"structured_output": {"answer": 5, "explanation": "x"}, "result": "ignored"}
    assert run_evals.extract_answer(payload) == (5, "x")


def test_extract_answer_falls_back_to_result_json():
    assert run_evals.extract_answer({"result": '{"answer": "China"}'}) == ("China", "")
    assert run_evals.extract_answer({"result": "plain text"})[0] is None


def test_golden_file_is_well_formed():
    golden = run_evals.load_golden()
    ids = [q["id"] for q in golden["questions"]]
    assert len(ids) == 20 and len(set(ids)) == 20
    for q in golden["questions"]:
        assert q["answer_type"] in {"number", "text", "id"}
        assert "select" in q["sql"].lower() and "select *" not in q["sql"].lower()
        assert "{gold}." in q["sql"] and "`" not in q["sql"]  # portable: no BigQuery-only quoting
        for spelling in ("countif", "format_date", "date_diff", "safe_divide"):
            assert spelling not in q["sql"].lower(), f"{q['id']}: {spelling} is BigQuery-only"
        assert q.get("scope", "metric") in {"metric", "lookup"}
        assert isinstance(q.get("expected"), dict) and "dev" in q["expected"]


def test_render_sql_per_target():
    sql = "select 1 as answer from {gold}.fct_orders"
    assert (
        run_evals.render_sql(sql, "dev")
        == "select 1 as answer from `intricate-ward-516615-q8`.thelook_dev_gold.fct_orders"
    )
    assert run_evals.render_sql(sql, "dbx").endswith(".thelook_dev_gold.fct_orders")
    assert "thelook_parity_gold" in run_evals.render_sql(sql, "parity")


def test_expected_for_reads_the_target():
    q = {"expected": {"dev": 1.0, "dbx": 2.0}}
    assert run_evals.expected_for(q, "dbx") == 2.0
    assert run_evals.expected_for({"expected": {"dev": 1.0}}, "dbx") is None


def test_each_warehouse_gets_only_its_own_tools():
    assert "mcp__bigquery__execute_sql" in run_evals.allowed_tools("dev")
    assert not [t for t in run_evals.allowed_tools("dbx") if t.startswith("mcp__bigquery")]


def test_mcp_servers_are_explicit_per_warehouse():
    dev = run_evals.mcp_args("dev")
    assert dev[1].endswith(".mcp.json") and dev[2] == "--strict-mcp-config"
    assert run_evals.mcp_args("dbx")[1:] == ['{"mcpServers": {}}', "--strict-mcp-config"]


def test_analyst_cannot_read_the_answer_key():
    assert "Read(./evals/**)" in run_evals.DISALLOWED_TOOLS
    assert "Read(./docs/eval-results*)" in run_evals.DISALLOWED_TOOLS


def test_report_paths():
    assert run_evals.report_path("dev", "claude").name == "eval-results.md"
    assert run_evals.report_path("dbx", "claude").name == "eval-results-dbx.md"
    assert run_evals.report_path("dbx", "genie").name == "eval-results-dbx-genie.md"


def test_genie_needs_databricks_and_a_space(monkeypatch):
    monkeypatch.delenv("DATABRICKS_GENIE_SPACE_ID", raising=False)
    with pytest.raises(SystemExit):
        run_evals.parse_args(["--analyst", "genie", "--target", "dev", "--genie-space-id", "x"])
    with pytest.raises(SystemExit):
        run_evals.parse_args(["--analyst", "genie", "--target", "dbx"])
    assert run_evals.parse_args(["--analyst", "genie", "--target", "dbx", "--genie-space-id", "x"]).analyst == "genie"


Q_NUM = {"answer_type": "number", "unit": "SEK"}
Q_PCT = {"answer_type": "number", "unit": "percent (0-100)"}
Q_TXT = {"answer_type": "text", "unit": "month as YYYY-MM"}
Q_LOOKUP = {"answer_type": "number", "unit": "customers", "scope": "lookup"}


@pytest.mark.parametrize(
    "q, expected, reply, ok",
    [
        (Q_NUM, 17059051.22, {"rows": [["17059051.22"]], "status": "COMPLETED"}, True),
        (Q_NUM, 100.0, {"rows": [["China", "100.4"]], "status": "COMPLETED"}, True),  # any cell of row 1
        (Q_NUM, 100.0, {"rows": [["China", "250"], ["Brazil", "100"]], "status": "COMPLETED"}, False),  # row 1 only
        (Q_NUM, 43.11, {"rows": [], "text": "Revenue grew by 43.11% from October.", "status": "COMPLETED"}, True),
        (Q_NUM, 1234567.0, {"rows": [], "text": "about 1,234,567 SEK", "status": "COMPLETED"}, True),
        (Q_PCT, 45.3, {"rows": [["0.4530"]], "status": "COMPLETED"}, True),  # fraction for a percent
        (Q_TXT, "2025-12", {"rows": [["2025-12-01T00:00:00.000Z", "9"]], "status": "COMPLETED"}, True),
        (Q_TXT, "China", {"rows": [["Brazil"]], "text": "China is second", "status": "COMPLETED"}, False),
        (Q_LOOKUP, 12487.0, {"rows": [], "text": "Signups are not certified.", "status": "COMPLETED"}, True),
        (Q_LOOKUP, 12487.0, {"rows": [["16438"]], "status": "COMPLETED"}, False),  # answered with a metric
        (Q_LOOKUP, 12487.0, {"rows": [], "status": "FAILED"}, False),  # an error is not a decline
    ],
)
def test_genie_correct(q, expected, reply, ok):
    assert run_evals.genie_correct(q, expected, reply)[0] is ok


def test_databricks_window_sql_escapes_and_filters_the_warehouse():
    from datetime import UTC, datetime

    t = datetime(2026, 12, 8, tzinfo=UTC)
    sql = run_evals.databricks_window_sql({"q'1": (t, t)}, "wh1")
    assert "('q''1', timestamp '2026-12-08T00:00:00+00:00'" in sql
    assert "compute.warehouse_id = 'wh1'" in sql
    assert "start_time between timestamp '2026-12-08T00:00:00+00:00'" in sql  # history scan is bounded


GOLDEN_ABC = {"questions": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}


@pytest.mark.parametrize(
    "only, limit, expected",
    [
        (None, None, ["a", "b", "c"]),  # default: all questions
        (None, 2, ["a", "b"]),
        (None, 10, ["a", "b", "c"]),  # limit above the count is fine
        ({"c", "a"}, None, ["a", "c"]),  # file order, not --only order
        ({"c", "b"}, 1, ["b"]),  # limit applies after --only
    ],
)
def test_select_questions(only, limit, expected):
    assert [q["id"] for q in run_evals.select_questions(GOLDEN_ABC, only, limit)] == expected


def test_limit_argument():
    assert run_evals.parse_args([]).limit is None
    assert run_evals.parse_args(["--limit", "5"]).limit == 5
    for bad in ("0", "-1", "x"):
        with pytest.raises(SystemExit):
            run_evals.parse_args(["--limit", bad])


def test_save_golden_round_trip_keeps_header(tmp_path):
    path = tmp_path / "golden.yaml"
    path.write_text("# header line\n# second\nquestions:\n  - id: a\n    sql: |\n      select 1 as answer\n")
    golden = run_evals.load_golden(path)
    golden["questions"][0]["expected"] = 1.0
    run_evals.save_golden(golden, path)
    text = path.read_text()
    assert text.startswith("# header line\n# second\n")
    assert run_evals.load_golden(path)["questions"][0] == {"id": "a", "sql": "select 1 as answer\n", "expected": 1.0}


def test_run_with_timeout_kills_the_whole_process_group():
    import subprocess
    import time

    # The child shell starts a grandchild that holds the pipe open, like the MCP toolbox does.
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_evals.run_with_timeout(["sh", "-c", "sleep 30 & sleep 30"], timeout=1, env={})
    assert time.monotonic() - t0 < 10


def test_timeouts_are_retried_once_and_wrong_answers_are_not(monkeypatch):
    import subprocess

    calls = []

    def fake(question, unit, model, timeout, budget, target):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("claude", timeout)
        return {"structured_output": {"answer": 1}, "total_cost_usd": 0.1}

    monkeypatch.setattr(run_evals, "ask_copilot", fake)
    args = run_evals.parse_args(["--target", "dev"])
    q = {"id": "a", "question": "q", "answer_type": "number", "expected": {"dev": 2.0}}
    r = run_evals.run_question(q, args)
    assert (r.attempts, len(calls), r.correct) == (2, 2, False)  # retried the timeout, not the miss
