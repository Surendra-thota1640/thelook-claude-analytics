from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fx_loader.client import FxRate
from fx_loader.loader import SCHEMA, load_rates, to_rows
from google.cloud import bigquery

LOADED_AT = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
RATES = [
    FxRate(date(2026, 12, 1), "EUR", "GBP", Decimal("0.83543")),
    FxRate(date(2026, 12, 1), "EUR", "SEK", Decimal("11.196")),
]


def _fake_client() -> MagicMock:
    client = MagicMock(spec=bigquery.Client)
    client.project = "proj"
    client.load_table_from_json.return_value.output_rows = len(RATES)
    return client


def test_schema_matches_contract() -> None:
    assert [(f.name, f.field_type) for f in SCHEMA] == [
        ("rate_date", "DATE"),
        ("base", "STRING"),
        ("currency", "STRING"),
        ("rate", "NUMERIC"),
        ("loaded_at", "TIMESTAMP"),
    ]


def test_to_rows_serializes_exactly() -> None:
    rows = to_rows(RATES, LOADED_AT)
    assert rows[0] == {
        "rate_date": "2026-12-01",
        "base": "EUR",
        "currency": "GBP",
        "rate": "0.83543",
        "loaded_at": "2026-12-03T06:00:00+00:00",
    }


def test_load_rates_uses_truncating_load_job_without_partitioning() -> None:
    client = _fake_client()

    n = load_rates(client, RATES, dataset="thelook_bronze", table="fx_rates_raw", loaded_at=LOADED_AT)

    assert n == 2
    ds = client.create_dataset.call_args.args[0]
    assert ds.dataset_id == "thelook_bronze"
    assert ds.location == "US"
    assert client.create_dataset.call_args.kwargs == {"exists_ok": True}

    client.load_table_from_json.assert_called_once()
    call = client.load_table_from_json.call_args
    rows, table_id = call.args
    cfg: bigquery.LoadJobConfig = call.kwargs["job_config"]
    assert table_id == "proj.thelook_bronze.fx_rates_raw"
    assert rows == to_rows(RATES, LOADED_AT)
    assert call.kwargs["location"] == "US"
    assert cfg.write_disposition == bigquery.WriteDisposition.WRITE_TRUNCATE
    assert cfg.source_format == bigquery.SourceFormat.NEWLINE_DELIMITED_JSON
    assert cfg.time_partitioning is None
    assert cfg.range_partitioning is None
    assert cfg.schema == SCHEMA
    client.load_table_from_json.return_value.result.assert_called_once()

    # No DML / streaming paths
    client.query.assert_not_called()
    client.insert_rows_json.assert_not_called()


def test_load_rates_refuses_empty_truncate() -> None:
    client = _fake_client()
    with pytest.raises(ValueError, match="zero rows"):
        load_rates(client, [], dataset="d", table="t", loaded_at=LOADED_AT)
    client.load_table_from_json.assert_not_called()
