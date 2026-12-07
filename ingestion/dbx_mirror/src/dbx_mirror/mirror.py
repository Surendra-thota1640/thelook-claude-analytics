"""Copy BigQuery tables into Databricks bronze Delta tables, unchanged (ADR 0004).

Each table goes BigQuery -> Arrow -> Parquet -> Unity Catalog volume -> CREATE TABLE AS
read_files(...). Rows are read with tabledata.list (the REST API without the Storage Read
API), which scans no bytes and is not billed, so the 1 GB sandbox budget is untouched.

Every run lands one snapshot, named by its UTC timestamp. Both warehouses must read the
same snapshot for the parity tests to mean anything: thelook is regenerated daily.
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementState
from google.cloud import bigquery

logger = logging.getLogger("dbx_mirror")

PUBLIC_PROJECT = "bigquery-public-data"
PUBLIC_DATASET = "thelook_ecommerce"
# Tables the dbt staging layer reads. inventory_items has no staging model, so it is skipped.
THELOOK_TABLES = ("orders", "order_items", "users", "products", "events", "distribution_centers")
FX_TABLE = "fx_rates_raw"

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class TableCopy:
    """One BigQuery table to copy, and the bronze table name it lands as."""

    bq_table: str  # project.dataset.table
    target_name: str


def plan(bq_project: str, bq_bronze_dataset: str, tables: list[str] | None = None) -> list[TableCopy]:
    """The tables to mirror: the thelook tables dbt stages, plus the FX rates."""
    wanted = list(tables) if tables else [*THELOOK_TABLES, FX_TABLE]
    copies = []
    for name in wanted:
        if name == FX_TABLE:
            copies.append(TableCopy(f"{bq_project}.{bq_bronze_dataset}.{FX_TABLE}", FX_TABLE))
        elif name in THELOOK_TABLES:
            copies.append(TableCopy(f"{PUBLIC_PROJECT}.{PUBLIC_DATASET}.{name}", name))
        else:
            raise ValueError(f"unknown table {name!r}; choose from {[*THELOOK_TABLES, FX_TABLE]}")
    return copies


def quote_ident(name: str) -> str:
    """Backtick-quote a Databricks identifier, accepting only plain names."""
    if not _IDENT.match(name):
        raise ValueError(f"not a plain identifier: {name!r}")
    return f"`{name}`"


def snapshot_id(now: datetime) -> str:
    """Folder name for one snapshot, e.g. 20261207T101500Z."""
    return now.strftime("%Y%m%dT%H%M%SZ")


def volume_path(catalog: str, schema: str, volume: str, snapshot: str, table: str) -> str:
    return f"/Volumes/{catalog}/{schema}/{volume}/{snapshot}/{table}.parquet"


def ctas_sql(
    catalog: str, schema: str, table: str, columns: list[str], path: str, snapshot: str, *, replace: bool
) -> str:
    """CREATE TABLE AS over the landed Parquet file, with columns listed explicitly."""
    fq = ".".join(quote_ident(p) for p in (catalog, schema, table))
    cols = ",\n    ".join(quote_ident(c) for c in columns)
    verb = "CREATE OR REPLACE TABLE" if replace else "CREATE TABLE"
    return (
        f"{verb} {fq}\n"
        f"COMMENT 'Mirrored from BigQuery by dbx-mirror, snapshot {snapshot}'\n"
        f"TBLPROPERTIES ('thelook.snapshot' = '{snapshot}')\n"
        f"AS SELECT\n    {cols}\n"
        f"FROM read_files('{path}', format => 'parquet')"
    )


def read_bigquery_table(client: bigquery.Client, table_id: str) -> pa.Table:
    """Read a whole table via tabledata.list: free, no bytes scanned."""
    table = client.get_table(table_id)
    logger.info("reading %s (%s rows, %.1f MB)", table_id, table.num_rows, (table.num_bytes or 0) / 1e6)
    rows = client.list_rows(table, page_size=50_000)
    return rows.to_arrow(create_bqstorage_client=False)


class Databricks:
    """The few Databricks calls the mirror needs: SQL on a warehouse, and volume uploads."""

    def __init__(self, client: WorkspaceClient, warehouse_id: str) -> None:
        self.client = client
        self.warehouse_id = warehouse_id

    def sql(self, statement: str, timeout_s: int = 900) -> None:
        resp = self.client.statement_execution.execute_statement(
            statement=statement, warehouse_id=self.warehouse_id, wait_timeout="30s"
        )
        deadline = time.monotonic() + timeout_s
        while resp.status and resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.monotonic() > deadline:
                self.client.statement_execution.cancel_execution(resp.statement_id)
                raise TimeoutError(f"statement timed out after {timeout_s}s: {statement[:80]}")
            time.sleep(2)
            resp = self.client.statement_execution.get_statement(resp.statement_id)
        state = resp.status.state if resp.status else None
        if state != StatementState.SUCCEEDED:
            error = resp.status.error.message if resp.status and resp.status.error else state
            raise RuntimeError(f"statement failed ({error}): {statement[:200]}")

    def upload(self, local: Path, remote: str) -> None:
        with local.open("rb") as f:
            self.client.files.upload(remote, f, overwrite=False)


def mirror(
    bq: bigquery.Client,
    dbx: Databricks,
    copies: list[TableCopy],
    *,
    catalog: str,
    schema: str,
    volume: str,
    snapshot: str,
    replace: bool,
) -> None:
    """Land each table as Parquet in the volume, then CREATE TABLE AS over it."""
    fq_schema = f"{quote_ident(catalog)}.{quote_ident(schema)}"
    dbx.sql(f"CREATE SCHEMA IF NOT EXISTS {fq_schema}")
    dbx.sql(f"CREATE VOLUME IF NOT EXISTS {fq_schema}.{quote_ident(volume)}")
    with tempfile.TemporaryDirectory() as tmp:
        for copy in copies:
            data = read_bigquery_table(bq, copy.bq_table)
            local = Path(tmp) / f"{copy.target_name}.parquet"
            pq.write_table(data, local)
            remote = volume_path(catalog, schema, volume, snapshot, copy.target_name)
            dbx.upload(local, remote)
            dbx.sql(ctas_sql(catalog, schema, copy.target_name, data.column_names, remote, snapshot, replace=replace))
            logger.info("landed %s.%s.%s (%s rows)", catalog, schema, copy.target_name, data.num_rows)
            local.unlink()
