"""Frankfurter API client: fetch a daily time series of FX rates."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import httpx
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.frankfurter.dev/v1"
DEFAULT_TIMEOUT_S = 30.0
MAX_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class FxRate:
    """One currency's rate against the base on one day (1 base = `rate` currency)."""

    rate_date: date
    base: str
    currency: str
    rate: Decimal


def _is_retryable(exc: BaseException) -> bool:
    """Retry on network errors, timeouts, HTTP 429 and 5xx; fail fast on other 4xx."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, httpx.TransportError)


@retry(
    retry=retry_if_exception(_is_retryable),
    stop=stop_after_attempt(MAX_ATTEMPTS),
    wait=wait_exponential_jitter(initial=1, max=30),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def _get_json(client: httpx.Client, path: str, params: dict[str, str]) -> dict:
    response = client.get(path, params=params)
    response.raise_for_status()
    # parse_float=Decimal keeps the published rate exact (0.8373, not 0.83729999...).
    return response.json(parse_float=Decimal)


def fetch_rates(
    start: date,
    end: date,
    base: str,
    symbols: list[str],
    *,
    base_url: str = DEFAULT_BASE_URL,
    client: httpx.Client | None = None,
) -> list[FxRate]:
    """Fetch daily rates for `symbols` against `base` from `start` to `end` inclusive.

    Frankfurter publishes ECB reference rates on business days only, so weekends and
    TARGET holidays are absent from the result.
    """
    if start > end:
        raise ValueError(f"start ({start}) must be on or before end ({end})")

    owns_client = client is None
    http = client or httpx.Client(base_url=base_url, timeout=DEFAULT_TIMEOUT_S)
    try:
        path = f"/{start.isoformat()}..{end.isoformat()}"
        params = {"base": base, "symbols": ",".join(symbols)}
        logger.info("Fetching %s rates for %s from %s to %s", base, ",".join(symbols), start, end)
        payload = _get_json(http, path, params)
    finally:
        if owns_client:
            http.close()

    return _parse_timeseries(payload, expected_base=base)


def _parse_timeseries(payload: dict, *, expected_base: str) -> list[FxRate]:
    base = payload.get("base")
    if base != expected_base:
        raise ValueError(f"API returned base {base!r}, expected {expected_base!r}")
    daily = payload.get("rates")
    if not isinstance(daily, dict):
        raise ValueError("API response has no 'rates' object")

    rates = [
        FxRate(rate_date=date.fromisoformat(day), base=base, currency=ccy, rate=Decimal(str(value)))
        for day, by_ccy in daily.items()
        for ccy, value in by_ccy.items()
    ]
    rates.sort(key=lambda r: (r.rate_date, r.currency))
    logger.info("Parsed %d rates across %d days", len(rates), len(daily))
    return rates
