from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fx_loader import cli
from fx_loader.client import FxRate

TODAY = date(2026, 12, 3)
RATES = [FxRate(date(2026, 12, 1), "EUR", "USD", Decimal("1.0907"))]


@pytest.fixture
def fetch(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock(return_value=RATES)
    monkeypatch.setattr(cli, "fetch_rates", m)
    return m


@pytest.fixture
def load(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    m = MagicMock(return_value=len(RATES))
    monkeypatch.setattr(cli, "load_rates", m)
    monkeypatch.setattr("google.cloud.bigquery.Client", MagicMock())
    return m


def test_defaults_fetch_last_365_days_and_load(fetch: MagicMock, load: MagicMock) -> None:
    assert cli.main([], today=TODAY) == 0

    start, end, base, symbols = fetch.call_args.args
    assert (start, end) == (date(2025, 12, 3), TODAY)
    assert base == "EUR"
    assert symbols == ["SEK", "USD", "GBP"]

    kwargs = load.call_args.kwargs
    assert (kwargs["dataset"], kwargs["table"]) == ("thelook_bronze", "fx_rates_raw")
    assert load.call_args.args[1] == RATES


def test_dry_run_skips_load(fetch: MagicMock, load: MagicMock) -> None:
    assert cli.main(["--dry-run"], today=TODAY) == 0
    load.assert_not_called()


def test_empty_fetch_returns_error(fetch: MagicMock, load: MagicMock) -> None:
    fetch.return_value = []
    assert cli.main([], today=TODAY) == 1
    load.assert_not_called()


def test_rejects_nonpositive_days() -> None:
    with pytest.raises(SystemExit):
        cli.parse_args(["--days", "0"])
