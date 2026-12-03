"""CLI entry point: `uv run fx-loader`."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from fx_loader.client import DEFAULT_BASE_URL, fetch_rates
from fx_loader.loader import earliest_order_date, load_rates

logger = logging.getLogger("fx_loader")

DEFAULT_PROJECT = "intricate-ward-516615-q8"
DEFAULT_DATASET = "thelook_bronze"
DEFAULT_TABLE = "fx_rates_raw"
DEFAULT_ORDERS_TABLE = f"{DEFAULT_PROJECT}.thelook_dev_staging.stg_orders"
DEFAULT_BASE = "EUR"
DEFAULT_SYMBOLS = ["SEK", "USD", "GBP"]
# Start this many days before the first order so the as-of join always finds a rate on or
# before it, even when the first order falls on a weekend or ECB holiday.
LOOKBACK_BUFFER_DAYS = 10


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="fx-loader",
        description=(
            "Fetch daily FX rates from Frankfurter, from the earliest order date in stg_orders to today, "
            "and load them into BigQuery (WRITE_TRUNCATE)."
        ),
    )
    p.add_argument("--project", default=DEFAULT_PROJECT, help="GCP project (default: %(default)s)")
    p.add_argument("--dataset", default=DEFAULT_DATASET, help="BigQuery dataset (default: %(default)s)")
    p.add_argument("--table", default=DEFAULT_TABLE, help="BigQuery table (default: %(default)s)")
    p.add_argument(
        "--orders-table",
        default=DEFAULT_ORDERS_TABLE,
        help="project.dataset.table whose min(created_at) sets the start date (default: %(default)s)",
    )
    p.add_argument(
        "--start-date",
        type=date.fromisoformat,
        help="Explicit start date (YYYY-MM-DD); skips the orders-table lookup",
    )
    p.add_argument("--base", default=DEFAULT_BASE, help="Base currency (default: %(default)s)")
    p.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="Comma-separated quote currencies (default: %(default)s)",
    )
    p.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Frankfurter API base URL (default: %(default)s)")
    p.add_argument("--dry-run", action="store_true", help="Fetch and log only; skip the BigQuery load")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug logging")
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None, *, today: date | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    from google.cloud import bigquery  # deferred so --help stays fast

    client: bigquery.Client | None = None
    if args.start_date is not None:
        start = args.start_date
    else:
        client = bigquery.Client(project=args.project, location="US")
        start = earliest_order_date(client, args.orders_table) - timedelta(days=LOOKBACK_BUFFER_DAYS)

    end = today or datetime.now(UTC).date()
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    base = args.base.upper()

    rates = fetch_rates(start, end, base, symbols, base_url=args.base_url)
    if not rates:
        logger.error("No rates returned for %s..%s; nothing loaded", start, end)
        return 1

    if args.dry_run:
        logger.info(
            "Dry run: fetched %d rates (%s..%s); skipping load", len(rates), rates[0].rate_date, rates[-1].rate_date
        )
        return 0

    client = client or bigquery.Client(project=args.project, location="US")
    n = load_rates(client, rates, dataset=args.dataset, table=args.table, loaded_at=datetime.now(UTC))
    logger.info("Loaded %d rows into %s.%s.%s", n, args.project, args.dataset, args.table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
