"""Load FX rates into BigQuery with a batch LOAD job (no DML, no streaming inserts)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime

from google.cloud import bigquery

from fx_loader.client import FxRate

logger = logging.getLogger(__name__)

LOCATION = "US"

SCHEMA: list[bigquery.SchemaField] = [
    bigquery.SchemaField("rate_date", "DATE", mode="REQUIRED", description="ECB reference date of the rate."),
    bigquery.SchemaField("base", "STRING", mode="REQUIRED", description="Base currency (ISO 4217)."),
    bigquery.SchemaField("currency", "STRING", mode="REQUIRED", description="Quote currency (ISO 4217)."),
    bigquery.SchemaField("rate", "NUMERIC", mode="REQUIRED", description="Units of currency per 1 unit of base."),
    bigquery.SchemaField("loaded_at", "TIMESTAMP", mode="REQUIRED", description="UTC time this load ran."),
]


def to_rows(rates: Sequence[FxRate], loaded_at: datetime) -> list[dict[str, str]]:
    """Serialize rates to JSON-safe rows. NUMERIC is sent as a string to keep it exact."""
    ts = loaded_at.isoformat()
    return [
        {
            "rate_date": r.rate_date.isoformat(),
            "base": r.base,
            "currency": r.currency,
            "rate": str(r.rate),
            "loaded_at": ts,
        }
        for r in rates
    ]


def load_rates(
    client: bigquery.Client,
    rates: Sequence[FxRate],
    *,
    dataset: str,
    table: str,
    loaded_at: datetime,
) -> int:
    """Replace `dataset.table` with `rates` via a WRITE_TRUNCATE load job. Returns rows loaded.

    The dataset is created in the US location if missing. The table is deliberately
    unpartitioned (sandbox tables expire after 60 days).
    """
    if not rates:
        raise ValueError("Refusing to WRITE_TRUNCATE with zero rows")

    ds = bigquery.Dataset(f"{client.project}.{dataset}")
    ds.location = LOCATION
    client.create_dataset(ds, exists_ok=True)

    table_id = f"{client.project}.{dataset}.{table}"
    job_config = bigquery.LoadJobConfig(
        schema=SCHEMA,
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        create_disposition=bigquery.CreateDisposition.CREATE_IF_NEEDED,
    )
    rows = to_rows(rates, loaded_at)
    logger.info("Starting load job: %d rows -> %s (WRITE_TRUNCATE)", len(rows), table_id)
    job = client.load_table_from_json(rows, table_id, job_config=job_config, location=LOCATION)
    job.result()  # raises on job failure
    logger.info("Load job %s done: %s rows in %s", job.job_id, job.output_rows, table_id)
    return len(rows)
