from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from fx_loader import client as client_mod
from tenacity import wait_none

SAMPLE_PAYLOAD = {
    "amount": 1.0,
    "base": "EUR",
    "start_date": "2026-11-27",
    "end_date": "2026-12-01",
    "rates": {
        "2026-11-27": {"GBP": 0.83504, "SEK": 11.208, "USD": 1.0957},
        "2026-11-30": {"GBP": 0.8349, "SEK": 11.232, "USD": 1.0894},
        "2026-12-01": {"GBP": 0.83543, "SEK": 11.196, "USD": 1.0907},
    },
}


@pytest.fixture(autouse=True)
def no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make tenacity retry instantly so tests stay fast."""
    monkeypatch.setattr(client_mod._get_json.retry, "wait", wait_none())


@pytest.fixture
def mock_http() -> Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client]:
    """Build an httpx.Client whose transport is the given handler (no network)."""

    def make(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
        return httpx.Client(base_url="https://api.test/v1", transport=httpx.MockTransport(handler))

    return make
