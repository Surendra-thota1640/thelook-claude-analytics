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
        assert "thelook_dev_gold" in q["sql"]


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
