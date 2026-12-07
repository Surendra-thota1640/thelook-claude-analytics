from __future__ import annotations

from datetime import UTC, datetime

import pytest
from dbx_mirror.mirror import FX_TABLE, THELOOK_TABLES, ctas_sql, plan, quote_ident, snapshot_id, volume_path


def test_plan_defaults_to_thelook_tables_and_fx() -> None:
    copies = plan("proj", "bronze")
    assert [c.target_name for c in copies] == [*THELOOK_TABLES, FX_TABLE]
    assert copies[0].bq_table == "bigquery-public-data.thelook_ecommerce.orders"
    assert copies[-1].bq_table == "proj.bronze.fx_rates_raw"


def test_plan_subset_and_unknown() -> None:
    assert [c.target_name for c in plan("p", "b", ["users"])] == ["users"]
    with pytest.raises(ValueError, match="unknown table"):
        plan("p", "b", ["inventory_items"])


@pytest.mark.parametrize("bad", ["a.b", "a`b", "1abc", "drop table x", ""])
def test_quote_ident_rejects_non_identifiers(bad: str) -> None:
    with pytest.raises(ValueError):
        quote_ident(bad)


def test_snapshot_and_volume_path() -> None:
    snap = snapshot_id(datetime(2026, 12, 7, 10, 15, 0, tzinfo=UTC))
    assert snap == "20261207T101500Z"
    assert volume_path("workspace", "thelook_bronze", "landing", snap, "orders") == (
        "/Volumes/workspace/thelook_bronze/landing/20261207T101500Z/orders.parquet"
    )


def test_ctas_lists_columns_and_only_replaces_when_asked() -> None:
    sql = ctas_sql(
        "workspace", "thelook_bronze", "orders", ["order_id", "status"], "/Volumes/x.parquet", "S1", replace=False
    )
    assert sql.startswith("CREATE TABLE `workspace`.`thelook_bronze`.`orders`")
    assert "`order_id`,\n    `status`" in sql
    assert "*" not in sql
    assert "'thelook.snapshot' = 'S1'" in sql
    assert ctas_sql("c", "s", "t", ["a"], "/p", "S", replace=True).startswith("CREATE OR REPLACE TABLE")


def test_snapshot_bigquery_copies_labels_and_guards_overwrite() -> None:
    from unittest.mock import MagicMock

    from dbx_mirror.mirror import snapshot_bigquery
    from google.cloud import bigquery

    client = MagicMock()
    client.get_table.return_value = MagicMock(labels={"team": "x"}, num_rows=10)
    copies = plan("proj", "bronze", ["orders", "fx_rates_raw"])
    pinned = snapshot_bigquery(
        client, copies, project="proj", dataset="snap", snapshot="20261207T101500Z", replace=False
    )

    assert [c.bq_table for c in pinned] == ["proj.snap.orders", "proj.snap.fx_rates_raw"]
    assert [c.target_name for c in pinned] == ["orders", "fx_rates_raw"]
    src, dest = client.copy_table.call_args_list[0].args
    assert (src, dest) == ("bigquery-public-data.thelook_ecommerce.orders", "proj.snap.orders")
    config = client.copy_table.call_args_list[0].kwargs["job_config"]
    assert config.write_disposition == bigquery.WriteDisposition.WRITE_EMPTY
    assert client.get_table.return_value.labels == {"team": "x", "thelook_snapshot": "20261207t101500z"}

    snapshot_bigquery(client, copies[:1], project="proj", dataset="snap", snapshot="S", replace=True)
    config = client.copy_table.call_args_list[-1].kwargs["job_config"]
    assert config.write_disposition == bigquery.WriteDisposition.WRITE_TRUNCATE
