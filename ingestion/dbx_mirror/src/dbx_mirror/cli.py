"""CLI entry point: `uv run dbx-mirror` (see `make mirror`)."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Sequence
from datetime import UTC, datetime

from databricks.sdk import WorkspaceClient
from google.cloud import bigquery

from dbx_mirror.mirror import Databricks, mirror, plan, snapshot_bigquery, snapshot_id

DEFAULT_BQ_PROJECT = "intricate-ward-516615-q8"
DEFAULT_BQ_BRONZE = "thelook_bronze"
DEFAULT_BQ_SNAPSHOT = "thelook_snapshot"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="dbx-mirror",
        description=(
            "Pin a snapshot of thelook and the FX rates: copy them into a BigQuery snapshot dataset, "
            "then load that copy into Databricks bronze Delta tables."
        ),
    )
    p.add_argument("--bq-project", default=DEFAULT_BQ_PROJECT, help="GCP project (default: %(default)s)")
    p.add_argument("--bq-bronze-dataset", default=DEFAULT_BQ_BRONZE, help="Dataset with fx_rates_raw")
    p.add_argument(
        "--bq-snapshot-dataset", default=DEFAULT_BQ_SNAPSHOT, help="BigQuery snapshot dataset (default: %(default)s)"
    )
    p.add_argument("--profile", default=os.environ.get("DATABRICKS_CONFIG_PROFILE"), help="Databricks CLI profile")
    p.add_argument("--warehouse-id", default=os.environ.get("DATABRICKS_WAREHOUSE_ID"), help="SQL warehouse id")
    p.add_argument("--catalog", default=os.environ.get("DBX_CATALOG", "workspace"), help="Unity Catalog catalog")
    p.add_argument("--schema", default="thelook_bronze", help="Target schema (default: %(default)s)")
    p.add_argument("--volume", default="landing", help="Volume for the Parquet files (default: %(default)s)")
    p.add_argument("--tables", help="Comma-separated subset of tables (default: all)")
    p.add_argument(
        "--replace",
        action="store_true",
        help=(
            "Replace snapshot tables that already exist (BigQuery WRITE_TRUNCATE, Databricks CREATE OR REPLACE). "
            "Without it, existing tables fail."
        ),
    )
    p.add_argument("-v", "--verbose", action="store_true", help="Debug logging")
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    if not args.warehouse_id:
        raise SystemExit("Set --warehouse-id or DATABRICKS_WAREHOUSE_ID (see docs/databricks.md).")
    copies = plan(args.bq_project, args.bq_bronze_dataset, args.tables.split(",") if args.tables else None)
    snapshot = snapshot_id(datetime.now(UTC))
    bq = bigquery.Client(project=args.bq_project, location="US")
    pinned = snapshot_bigquery(
        bq, copies, project=args.bq_project, dataset=args.bq_snapshot_dataset, snapshot=snapshot, replace=args.replace
    )
    mirror(
        bq,
        Databricks(WorkspaceClient(profile=args.profile), args.warehouse_id),
        pinned,
        catalog=args.catalog,
        schema=args.schema,
        volume=args.volume,
        snapshot=snapshot,
        replace=args.replace,
    )
    logging.getLogger("dbx_mirror").info("snapshot %s complete", snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
