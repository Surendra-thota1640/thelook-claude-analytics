from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

_SPEC = importlib.util.spec_from_file_location(
    "export_metric_views", Path(__file__).parents[1] / "export_metric_views.py"
)
emv = importlib.util.module_from_spec(_SPEC)
sys.modules["export_metric_views"] = emv
_SPEC.loader.exec_module(emv)


def _rel(alias: str) -> dict:
    return {"alias": alias, "schema_name": "gold", "database": "proj", "relation_name": f"proj.gold.{alias}"}


def _metric(name: str, type_: str, **params) -> dict:
    base = {"measure": None, "numerator": None, "denominator": None, "input_measures": []}
    base.update(params)
    return {
        "name": name,
        "type": type_,
        "type_params": base,
        "filter": None,
        "label": name.title(),
        "description": f"{name} desc",
        "config": {"meta": {"certified": True, "owner": "ae"}},
    }


def _measure_ref(name: str) -> dict:
    return {"name": name, "filter": None, "alias": None, "join_to_timespine": False, "fill_nulls_with": None}


MANIFEST = {
    "semantic_models": [
        {
            "name": "items",
            "description": "Items.",
            "node_relation": _rel("fct_items"),
            "defaults": {"agg_time_dimension": "order_date"},
            "entities": [
                {"name": "item", "type": "primary", "expr": "item_id"},
                {"name": "customer", "type": "foreign", "expr": "customer_id"},
            ],
            "dimensions": [
                {"name": "order_date", "type": "time", "expr": None},
                {"name": "category", "type": "categorical", "expr": None, "description": "Category."},
            ],
            "measures": [
                {"name": "revenue", "agg": "sum", "expr": "net_price"},
                {"name": "order_count", "agg": "count_distinct", "expr": "order_id"},
            ],
        },
        {
            "name": "customers",
            "description": "Customers.",
            "node_relation": _rel("dim_customers"),
            "defaults": {"agg_time_dimension": "first_order_date"},
            "entities": [{"name": "customer", "type": "primary", "expr": "customer_id"}],
            "dimensions": [
                {"name": "first_order_date", "type": "time", "expr": None},
                {"name": "traffic_source", "type": "categorical", "expr": "acquisition_source"},
            ],
            "measures": [],
        },
    ],
    "metrics": [
        _metric("revenue", "simple", measure=_measure_ref("revenue"), input_measures=[_measure_ref("revenue")]),
        _metric("orders", "simple", measure=_measure_ref("order_count"), input_measures=[_measure_ref("order_count")]),
        _metric(
            "aov",
            "ratio",
            numerator={"name": "revenue"},
            denominator={"name": "orders"},
            input_measures=[_measure_ref("revenue"), _measure_ref("order_count")],
        ),
    ],
}


def _view(manifest: dict = MANIFEST) -> dict:
    (sql,) = emv.render(manifest, "cat", "metrics").values()
    return yaml.safe_load(sql.split("AS $$\n", 1)[1].rsplit("$$", 1)[0])


def test_render_builds_one_view_per_model_with_metrics() -> None:
    out = emv.render(MANIFEST, "cat", "metrics")
    assert list(out) == ["mv_items.sql"]
    sql = out["mv_items.sql"]
    assert sql.startswith(emv.HEADER)
    assert "CREATE OR REPLACE VIEW cat.metrics.mv_items\nWITH METRICS\nLANGUAGE YAML\nAS $$\n" in sql


def test_view_maps_joins_dimensions_and_measures() -> None:
    view = _view()
    assert view["source"] == "cat.gold.fct_items"
    assert view["joins"] == [
        {
            "name": "dim_customer",
            "source": "cat.gold.dim_customers",
            "on": "source.customer_id = dim_customer.customer_id",
        }
    ]
    dims = {d["name"]: d["expr"] for d in view["dimensions"]}
    assert dims["metric_time__day"] == "order_date"
    assert dims["metric_time__week"] == "DATE_TRUNC('WEEK', order_date)"
    assert dims["item__category"] == "category"
    assert dims["customer__traffic_source"] == "dim_customer.acquisition_source"
    measures = {m["name"]: m for m in view["measures"]}
    assert [m["name"] for m in view["measures"]] == ["orders", "revenue", "aov"]  # simple first, then ratios
    assert measures["revenue"]["expr"] == "SUM(net_price)"
    assert measures["orders"]["expr"] == "COUNT(DISTINCT order_id)"
    assert measures["aov"]["expr"] == "CAST(MEASURE(`revenue`) AS DOUBLE) / NULLIF(MEASURE(`orders`), 0)"
    assert measures["aov"]["comment"].startswith("[certified, owner: ae]")
    assert measures["aov"]["display_name"] == "Aov"


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda m: m["metrics"][0].update(filter={"where_filters": ["x"]}), "has a filter"),
        (lambda m: m["semantic_models"][0]["measures"][0].update(agg="percentile"), "not supported"),
        (lambda m: m["metrics"][2].update(type="derived"), "type derived"),
    ],
)
def test_unsupported_features_fail_loudly(mutate, message) -> None:
    manifest = copy.deepcopy(MANIFEST)
    mutate(manifest)
    with pytest.raises(emv.UnsupportedError, match=message):
        emv.render(manifest, "cat", "metrics")


def test_check_mode_detects_stale_files(tmp_path: Path) -> None:
    manifest = tmp_path / "semantic_manifest.json"
    manifest.write_text(json.dumps(MANIFEST))
    out = tmp_path / "metric_views"
    args = ["--manifest", str(manifest), "--out-dir", str(out), "--catalog", "cat", "--schema", "metrics"]
    assert emv.main([*args, "--check"]) == 1
    assert emv.main(args) == 0
    assert emv.main([*args, "--check"]) == 0
    (out / "mv_items.sql").write_text("-- edited by hand\n")
    assert emv.main([*args, "--check"]) == 1
