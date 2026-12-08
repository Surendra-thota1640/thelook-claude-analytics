from __future__ import annotations

import importlib.util
import io
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import BadRequest

_SPEC = importlib.util.spec_from_file_location("dry_run", Path(__file__).parents[1] / "dry_run.py")
dry_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dry_run)

GB = 1_000_000_000


def _client(total_bytes: int | None = None, error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if error is not None:
        client.query.side_effect = error
    else:
        client.query.return_value.total_bytes_processed = total_bytes
    return client


@pytest.fixture
def sql_file(tmp_path: Path) -> Path:
    f = tmp_path / "q.sql"
    f.write_text("select 1\n")
    return f


def test_within_budget_prints_bytes_and_passes(sql_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = _client(total_bytes=123_456_789)

    assert dry_run.main([str(sql_file)], client=client) == 0

    out = capsys.readouterr().out
    assert "Bytes processed: 123,456,789 (123.46 MB)" in out
    cfg = client.query.call_args.kwargs["job_config"]
    assert cfg.dry_run is True
    assert cfg.use_query_cache is False
    assert client.query.call_args.args[0] == "select 1"


def test_exactly_one_gb_passes(sql_file: Path) -> None:
    assert dry_run.main([str(sql_file)], client=_client(total_bytes=GB)) == 0


def test_over_one_gb_fails(sql_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert dry_run.main([str(sql_file)], client=_client(total_bytes=GB + 1)) == 1
    captured = capsys.readouterr()
    assert "Bytes processed: 1,000,000,001" in captured.out
    assert "FAIL" in captured.err


def test_custom_budget(sql_file: Path) -> None:
    assert dry_run.main([str(sql_file), "--max-bytes", "100"], client=_client(total_bytes=101)) == 1


def test_invalid_query_returns_2(sql_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = _client(error=BadRequest("Syntax error: Unexpected end of script"))
    assert dry_run.main([str(sql_file)], client=client) == 2
    assert "Syntax error" in capsys.readouterr().err


def test_missing_file_returns_2(tmp_path: Path) -> None:
    client = _client(total_bytes=0)
    assert dry_run.main([str(tmp_path / "nope.sql")], client=client) == 2
    client.query.assert_not_called()


def test_rejects_uncompiled_jinja(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "model.sql"
    f.write_text("select order_id from {{ ref('fct_orders') }}")
    client = _client(total_bytes=0)
    assert dry_run.main([str(f)], client=client) == 2
    assert "dbt compile" in capsys.readouterr().err
    client.query.assert_not_called()


def test_reads_mf_explain_output_from_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    explain = (
        "✔ Success 🦄 - query completed after 0.2 seconds\n"
        "🔎 SQL (remove --explain to see data or add --show-dataflow-plan to see the generated dataflow plan):\n"
        "SELECT SUM(x) AS revenue_sek FROM `p.d.t`\n"
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(explain))
    client = _client(total_bytes=10)

    assert dry_run.main(["-"], client=client) == 0
    assert client.query.call_args.args[0] == "SELECT SUM(x) AS revenue_sek FROM `p.d.t`"


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, "0 B"), (999, "999 B"), (1_500, "1.50 KB"), (GB, "1.00 GB"), (2_500_000_000_000, "2.50 TB")],
)
def test_human_bytes(n: int, expected: str) -> None:
    assert dry_run.human_bytes(n) == expected


# --------------------------------------------------------------------------- Databricks (dbx)

PLAN = """== Optimized Logical Plan ==
Aggregate [country#1], [country#1, sum(x#2) AS s#3], Statistics(sizeInBytes=10.0 KiB, ColumnStat: N/A)
+- Join Inner, (a#4 = b#5), Statistics(sizeInBytes=20.0 MiB, ColumnStat: N/A)
   :- Relation workspace.thelook_dev_gold.fct_order_items[a#4] parquet, Statistics(sizeInBytes=13.8 MiB)
   +- Relation workspace.thelook_dev_gold.dim_customers[b#5] parquet, Statistics(sizeInBytes=2.0 MiB, ColumnStat: N/A)
   +- Relation workspace.thelook_dev_gold.dim_customers[b#9] parquet, Statistics(sizeInBytes=2.0 MiB, ColumnStat: N/A)

== Physical Plan ==
PhotonScan parquet workspace.thelook_dev_gold.big Statistics(sizeInBytes=99.0 GiB)
"""


def test_explain_size_sums_each_table_once() -> None:
    total, tables = dry_run.explain_size(PLAN)
    assert tables == {
        "workspace.thelook_dev_gold.fct_order_items": int(13.8 * 2**20),
        "workspace.thelook_dev_gold.dim_customers": 2 * 2**20,
    }
    assert total == sum(tables.values())  # the physical plan and repeated scans are ignored


def test_explain_size_reports_planning_error() -> None:
    with pytest.raises(dry_run.InvalidQueryError, match="UNRESOLVED_COLUMN"):
        dry_run.explain_size("Error occurred during query planning: \n[UNRESOLVED_COLUMN] `nope`\n'Project")


def _dbx(plan: str) -> MagicMock:
    dbx = MagicMock()
    dbx.query.return_value = (["plan"], [[part] for part in plan.split("\n\n")])  # a plan may span rows
    return dbx


def test_dbx_target_uses_explain_cost(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    f = tmp_path / "q.sql"
    f.write_text("select country from workspace.thelook_dev_gold.fct_order_items")
    dbx = _dbx(PLAN)
    assert dry_run.main([str(f), "--target", "dbx"], dbx=dbx) == dry_run.EXIT_OK
    assert dbx.query.call_args.args[0].startswith("EXPLAIN COST select country")
    out = capsys.readouterr().out
    assert "reads workspace.thelook_dev_gold.dim_customers: 2.10 MB" in out
    assert "OK: within budget" in out


def test_dbx_target_over_budget_and_invalid(tmp_path: Path) -> None:
    f = tmp_path / "q.sql"
    f.write_text("select 1")
    assert dry_run.main([str(f), "--target", "dbx", "--max-bytes", "1000"], dbx=_dbx(PLAN)) == dry_run.EXIT_OVER_BUDGET
    bad = _dbx("Error occurred during query planning: \n\n[PARSE_SYNTAX_ERROR] x")
    assert dry_run.main([str(f), "--target", "dbx"], dbx=bad) == dry_run.EXIT_INVALID


def test_show_target(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DBT_TARGET", "dbx")
    assert dry_run.main(["--show-target"]) == dry_run.EXIT_OK
    assert "Warehouse: Databricks (DBT_TARGET=dbx)" in capsys.readouterr().out
