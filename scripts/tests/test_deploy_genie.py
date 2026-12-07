from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("deploy_genie", Path(__file__).parents[1] / "deploy_genie.py")
genie = importlib.util.module_from_spec(_SPEC)
sys.modules["deploy_genie"] = genie
_SPEC.loader.exec_module(genie)


def test_space_uses_only_generated_metric_views_and_is_api_valid() -> None:
    space = genie.build_space("cat", "metrics")
    ids = [t["identifier"] for t in space["data_sources"]["tables"]]
    assert ids == ["cat.metrics.mv_customers", "cat.metrics.mv_order_items"]  # sorted, metric views only
    for table in space["data_sources"]["tables"]:
        names = [c["column_name"] for c in table["column_configs"]]
        assert names == sorted(names)
    samples = space["config"]["sample_questions"]
    assert [s["id"] for s in samples] == sorted(s["id"] for s in samples)
    assert all(len(s["id"]) == 32 and int(s["id"], 16) >= 0 for s in samples)
    assert len(space["instructions"]["text_instructions"]) == 1  # API allows at most one


def test_space_holds_no_metric_formulas_and_is_deterministic() -> None:
    text = json.dumps(genie.build_space())
    for formula in ("SUM(", "COUNT(", "net_sale_price", "NULLIF"):
        assert formula not in text
    assert genie.build_space() == genie.build_space()
    assert len(genie.INSTRUCTIONS) < 2000


def test_committed_space_file_is_up_to_date() -> None:
    committed = json.loads((Path(__file__).parents[2] / "genie" / "thelook_certified_kpis.json").read_text())
    assert committed == genie.build_space()
