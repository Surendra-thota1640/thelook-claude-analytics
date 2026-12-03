from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fx_loader import cli
from fx_loader.client import FxRate

TODAY = date(2026, 12, 3)
FIRST_ORDER = date(2019, 1, 2)
RATES = [FxRate(date(2026, 12, 1), "EUR", "USD", Decimal("1.0907"))]


@pytest.fixture
def fetch(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock(return_value=RATES)
    monkeypatch.setattr(cli, "fetch_rates", m)
    return m


@pytest.fixture
def earliest(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock(return_value=FIRST_ORDER)
    monkeypatch.setattr(cli, "earliest_order_date", m)
    return m


@pytest.fixture
def load(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock(return_value=len(RATES))
    monkeypatch.setattr(cli, "load_rates", m)
    return m


@pytest.fixture(autouse=True)
def bq_client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock()
    monkeypatch.setattr("google.cloud.bigquery.Client", m)
    return m


def test_defaults_backfill_from_first_order_and_load(fetch: MagicMock, earliest: MagicMock, load: MagicMock) -> None:
    assert cli.main([], today=TODAY) == 0

    assert earliest.call_args.args[1] == "intricate-ward-516615-q8.thelook_dev_staging.stg_orders"
    start, end, base, symbols = fetch.call_args.args
    assert start == date(2018, 12, 23)  # first order minus LOOKBACK_BUFFER_DAYS
    assert start < FIRST_ORDER
    assert end == TODAY
    assert base == "EUR"
    assert symbols == ["SEK", "USD", "GBP"]

    kwargs = load.call_args.kwargs
    assert (kwargs["dataset"], kwargs["table"]) == ("thelook_bronze", "fx_rates_raw")
    assert load.call_args.args[1] == RATES


def test_orders_table_override(fetch: MagicMock, earliest: MagicMock, load: MagicMock) -> None:
    assert cli.main(["--orders-table", "p.d.orders"], today=TODAY) == 0
    assert earliest.call_args.args[1] == "p.d.orders"


def test_explicit_start_date_skips_lookup(fetch: MagicMock, earliest: MagicMock, load: MagicMock) -> None:
    assert cli.main(["--start-date", "2024-06-01"], today=TODAY) == 0
    earliest.assert_not_called()
    assert fetch.call_args.args[0] == date(2024, 6, 1)


def test_dry_run_skips_load(fetch: MagicMock, earliest: MagicMock, load: MagicMock) -> None:
    assert cli.main(["--dry-run"], today=TODAY) == 0
    load.assert_not_called()


def test_empty_fetch_returns_error(fetch: MagicMock, earliest: MagicMock, load: MagicMock) -> None:
    fetch.return_value = []
    assert cli.main([], today=TODAY) == 1
    load.assert_not_called()


def test_rejects_bad_start_date() -> None:
    with pytest.raises(SystemExit):
        cli.parse_args(["--start-date", "not-a-date"])
