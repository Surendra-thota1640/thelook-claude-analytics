"""Governance gate for the certified KPIs (runs in CI with pytest; no warehouse needed).

A metric in dbt/models/semantic/_semantic.yml is a published KPI: it is generated into the
Databricks Metric Views, answered by Claude and Genie, and shown in the dashboard. So every
metric must say what it means and who owns it, and every certified metric must be proved
equal on both warehouses by `make parity`. A PR that breaks any of this fails CI.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SEMANTIC = REPO / "dbt" / "models" / "semantic" / "_semantic.yml"

_SPEC = importlib.util.spec_from_file_location("parity", REPO / "scripts" / "parity.py")
parity = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("parity", parity)
_SPEC.loader.exec_module(parity)

METRICS = yaml.safe_load(SEMANTIC.read_text())["metrics"]


def _meta(metric: dict) -> dict:
    return (metric.get("config") or {}).get("meta") or {}


@pytest.mark.parametrize("metric", METRICS, ids=lambda m: m["name"])
def test_every_metric_is_documented_owned_and_certified(metric: dict) -> None:
    assert metric.get("label"), "needs a label: it becomes the display name in BI tools and Genie"
    assert (metric.get("description") or "").strip(), "needs a description: the business definition"
    meta = _meta(metric)
    assert meta.get("owner"), "needs config.meta.owner: the domain team that approves changes"
    # Every metric is published (Metric Views, Genie, dashboard), so it must be certified.
    # To stage a draft metric, keep it out of _semantic.yml until its owner certifies it.
    assert meta.get("certified") is True, "published metrics must be certified (config.meta.certified: true)"


def test_every_certified_metric_has_a_parity_check() -> None:
    certified = [m["name"] for m in METRICS if _meta(m).get("certified") is True]
    missing = parity.uncovered(certified, parity.load_config(parity.CONFIG))
    assert not missing, f"certified metrics without a parity suite in scripts/parity.yml: {missing}"
