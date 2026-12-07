from __future__ import annotations

import csv
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("parity", Path(__file__).parents[1] / "parity.py")
parity = importlib.util.module_from_spec(_SPEC)
sys.modules["parity"] = parity  # dataclasses look the module up here
_SPEC.loader.exec_module(parity)

CFG = {
    "targets": ["dev", "dbx"],
    "window": {"start": "2025-01-01", "end": "2025-03-31"},
    "tolerance": {"default": 0, "revenue_sek": 0.01},
    "suites": [{"name": "s", "metrics": ["revenue_sek", "orders"], "slices": [["metric_time__month"]]}],
}


def test_normalize_key_aligns_adapter_timestamp_formats() -> None:
    assert parity.normalize_key("2025-01-01T00:00:00") == "2025-01-01"
    assert parity.normalize_key("2025-01-01 00:00:00") == "2025-01-01"
    assert parity.normalize_key("2025-01-01") == "2025-01-01"
    assert parity.normalize_key(" Germany ") == "Germany"


def test_compare_exact_counts_and_amount_tolerance() -> None:
    rows = {
        "dev": [{"metric_time__month": "2025-01-01 00:00:00", "revenue_sek": "100.004", "orders": "5"}],
        "dbx": [{"metric_time__month": "2025-01-01T00:00:00", "revenue_sek": "100.010", "orders": "5"}],
    }
    results = parity.compare(rows, ["metric_time__month"], ["revenue_sek", "orders"], CFG)
    assert [r.ok for r in results] == [True, True]
    assert results[0].max_diff == Decimal("0.006")


def test_compare_flags_count_diff_missing_rows_and_nulls() -> None:
    rows = {
        "dev": [
            {"k": "a", "orders": "5"},
            {"k": "b", "orders": "1"},
            {"k": "c", "orders": "2"},
        ],
        "dbx": [
            {"k": "a", "orders": "6"},
            {"k": "c", "orders": ""},
            {"k": "d", "orders": "1"},
        ],
    }
    (r,) = parity.compare(rows, ["k"], ["orders"], CFG)
    assert not r.ok
    text = "\n".join(r.problems)
    assert "('b',) only on dev" in text
    assert "('d',) only on dbx" in text
    assert "dev=5 dbx=6" in text
    assert "dev=2 dbx=None" in text


def test_compare_rejects_duplicate_keys() -> None:
    rows = {"dev": [{"k": "a", "orders": "1"}, {"k": "a", "orders": "2"}], "dbx": []}
    with pytest.raises(ValueError, match="duplicate key"):
        parity.compare(rows, ["k"], ["orders"], CFG)


def test_certified_metrics_and_coverage() -> None:
    manifest = {
        "metrics": {
            "m1": {"name": "revenue_sek", "config": {"meta": {"certified": True, "owner": "ae"}}},
            "m2": {"name": "draft_metric", "config": {"meta": {}}},
            "m3": {"name": "margin", "config": {"meta": {"certified": True}}},
        }
    }
    certified = parity.certified_metrics(manifest)
    assert certified == {"revenue_sek": "ae", "margin": ""}
    assert parity.uncovered(list(certified), CFG) == ["margin"]


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: dict) -> Path:
    cfg_path = tmp_path / "parity.yml"
    cfg_path.write_text(json.dumps(CFG))  # JSON is valid YAML
    dbt_dir = tmp_path / "dbt"
    (dbt_dir / "target").mkdir(parents=True)
    (dbt_dir / "target" / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(parity, "DBT_DIR", dbt_dir)
    return cfg_path


def test_main_end_to_end_with_fake_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = {"metrics": {"m": {"name": "orders", "config": {"meta": {"certified": True, "owner": "ae"}}}}}
    cfg_path = _setup(tmp_path, monkeypatch, manifest)
    parsed: list[str] = []
    values = {"dev": "5", "dbx": "5"}

    def runner(target, metrics, group_by, window, out):
        _write_csv(out, [{"metric_time__month": "2025-01-01", "revenue_sek": "1.00", "orders": values[target]}])

    report = tmp_path / "report.md"
    argv = ["--config", str(cfg_path), "--report", str(report), "--work-dir", str(tmp_path / "w")]
    assert parity.main(argv, runner=runner, parse=parsed.append) == parity.EXIT_OK
    assert parsed == ["dev", "dev", "dbx", "dev"]  # coverage, each target, back to the default
    assert "**2/2 checks match.**" in report.read_text()

    values["dbx"] = "6"
    assert parity.main(argv, runner=runner, parse=parsed.append) == parity.EXIT_MISMATCH
    assert "MISMATCH" in report.read_text()


def test_main_fails_when_certified_metric_has_no_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = {"metrics": {"m": {"name": "margin", "config": {"meta": {"certified": True}}}}}
    cfg_path = _setup(tmp_path, monkeypatch, manifest)
    argv = ["--config", str(cfg_path), "--report", str(tmp_path / "r.md"), "--work-dir", str(tmp_path / "w")]
    assert parity.main(argv, runner=lambda *a: None, parse=lambda t: None) == parity.EXIT_CONFIG
