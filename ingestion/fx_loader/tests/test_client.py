from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest
from fx_loader.client import MAX_ATTEMPTS, FxRate, fetch_rates

from tests.conftest import SAMPLE_PAYLOAD

START, END = date(2026, 11, 27), date(2026, 12, 1)


def test_fetch_rates_builds_request_and_parses(mock_http) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=SAMPLE_PAYLOAD)

    rates = fetch_rates(START, END, "EUR", ["SEK", "USD", "GBP"], client=mock_http(handler))

    assert len(seen) == 1
    assert seen[0].url.path == "/v1/2026-11-27..2026-12-01"
    assert seen[0].url.params["base"] == "EUR"
    assert seen[0].url.params["symbols"] == "SEK,USD,GBP"

    assert len(rates) == 9
    assert rates[0] == FxRate(date(2026, 11, 27), "EUR", "GBP", Decimal("0.83504"))
    assert rates[-1] == FxRate(date(2026, 12, 1), "EUR", "USD", Decimal("1.0907"))
    assert rates == sorted(rates, key=lambda r: (r.rate_date, r.currency))


def test_rates_are_exact_decimals(mock_http) -> None:
    rates = fetch_rates(
        START, END, "EUR", ["GBP"], client=mock_http(lambda r: httpx.Response(200, json=SAMPLE_PAYLOAD))
    )
    gbp_1130 = next(r for r in rates if r.rate_date == date(2026, 11, 30) and r.currency == "GBP")
    assert str(gbp_1130.rate) == "0.8349"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retries_transient_http_errors(mock_http, status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status) if calls < 3 else httpx.Response(200, json=SAMPLE_PAYLOAD)

    rates = fetch_rates(START, END, "EUR", ["SEK"], client=mock_http(handler))
    assert calls == 3
    assert rates


def test_retries_transport_errors(mock_http) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("boom", request=request)
        return httpx.Response(200, json=SAMPLE_PAYLOAD)

    assert fetch_rates(START, END, "EUR", ["SEK"], client=mock_http(handler))
    assert calls == 2


def test_gives_up_after_max_attempts(mock_http) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(502)

    with pytest.raises(httpx.HTTPStatusError):
        fetch_rates(START, END, "EUR", ["SEK"], client=mock_http(handler))
    assert calls == MAX_ATTEMPTS


def test_does_not_retry_client_errors(mock_http) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"message": "not found"})

    with pytest.raises(httpx.HTTPStatusError):
        fetch_rates(START, END, "EUR", ["SEK"], client=mock_http(handler))
    assert calls == 1


def test_rejects_unexpected_base(mock_http) -> None:
    payload = {**SAMPLE_PAYLOAD, "base": "USD"}
    with pytest.raises(ValueError, match="base"):
        fetch_rates(START, END, "EUR", ["SEK"], client=mock_http(lambda r: httpx.Response(200, json=payload)))


def test_rejects_inverted_range() -> None:
    with pytest.raises(ValueError, match="start"):
        fetch_rates(END, START, "EUR", ["SEK"])
