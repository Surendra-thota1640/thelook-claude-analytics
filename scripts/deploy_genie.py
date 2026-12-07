"""Build and deploy the "thelook: certified KPIs" Genie space (ADR 0004, v2.0 M3).

The space is attached only to the Metric Views generated from _semantic.yml, so Genie
answers with the same certified definitions as `mf` (Claude) and the AI/BI dashboard. It
holds no metric formulas: column synonyms, value matching, short instructions and sample
questions only.

    uv run python scripts/deploy_genie.py --write    # write genie/thelook_certified_kpis.json
    uv run python scripts/deploy_genie.py            # write, then create or update the space

First deploy creates the space and prints its id: add DATABRICKS_GENIE_SPACE_ID=<id> to
.env so later deploys update the same space. Needs .env loaded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "genie" / "thelook_certified_kpis.json"
CATALOG = os.environ.get("DBX_CATALOG", "workspace")
SCHEMA = "thelook_dev_metrics"
TITLE = "thelook: certified KPIs"
DESCRIPTION = (
    "Answers questions about thelook ecommerce sales and customers using the certified metrics generated "
    "from the dbt semantic layer: net revenue (SEK), orders, net orders, average order value, new customers, "
    "repeat customers and repeat purchase rate, by month, week, country, category, department, order status "
    "and acquisition channel. These are the same definitions Claude's AI analyst and the AI/BI dashboard use."
)

# Space-only settings (no Metric View equivalent): synonyms and value matching on the
# categorical dimensions users name directly.
CATEGORICAL = {
    "mv_order_items": {
        "order_item__category": ["category", "product type", "product category"],
        "order_item__country": ["country", "market", "region"],
        "order_item__department": ["department", "gender", "Men", "Women"],
        "order_id__order_status": ["order status", "status", "cancelled", "returned"],
        "customer__country": ["customer country"],
        "customer__traffic_source": ["channel", "acquisition source", "marketing channel", "traffic source"],
    },
    "mv_customers": {
        "customer__country": ["country", "market", "region"],
        "customer__traffic_source": ["channel", "acquisition source", "marketing channel", "traffic source"],
    },
}
TIME = {
    "metric_time__day": ["date", "day"],
    "metric_time__week": ["week"],
    "metric_time__month": ["month"],
    "metric_time__quarter": ["quarter"],
    "metric_time__year": ["year"],
}
INSTRUCTIONS = """## DISAMBIGUATION
- "revenue", "sales" or "turnover" means the certified net revenue_sek (cancelled and returned items excluded).
- "GMV" or "gross revenue" is not a certified metric: say so and offer net revenue_sek instead.
- "new customers" are dated by their first order (metric_time on mv_customers), not by signup.

## DATA QUALITY NOTES
- Data runs to 2026-12-07, so the latest month is partial.

## CONSTRAINTS
- Answer only with the certified measures of the attached metric views.
- If no measure fits (margin, profit, signups, single-order lookups), say so instead of computing one.

## Instructions you must follow when providing summaries
- Name the metric and the exact date range used.
- Round SEK amounts to 2 decimals and rates to 1 decimal as a percentage."""
SAMPLE_QUESTIONS = [
    "What was total net revenue in SEK in 2025?",
    "Which country had the highest net revenue in Q3 2026?",
    "What was the average order value in SEK in the United States in November 2026?",
    "How many new customers acquired through the Search channel placed their first order in 2024?",
    "What is the repeat purchase rate of the 2023 customer cohort?",
]


def stable_id(*parts: str) -> str:
    """32-hex id derived from content, so the committed file only changes when content does."""
    return hashlib.md5("|".join(parts).encode()).hexdigest()


def column_configs(view: str) -> list[dict]:
    configs = [
        {"column_name": col, "synonyms": syns, "enable_format_assistance": True, "enable_entity_matching": True}
        for col, syns in CATEGORICAL[view].items()
    ]
    configs += [{"column_name": col, "synonyms": syns} for col, syns in TIME.items()]
    return sorted(configs, key=lambda c: c["column_name"])


def build_space(catalog: str = CATALOG, schema: str = SCHEMA) -> dict:
    views = sorted(CATEGORICAL)
    return {
        "version": 2,
        "config": {
            "sample_questions": sorted(
                ({"id": stable_id("sample", q), "question": [q]} for q in SAMPLE_QUESTIONS), key=lambda x: x["id"]
            )
        },
        # Metric Views go under "tables": the API files them there (it normalizes a
        # "metric_views" key into "tables"), and this keeps the committed file identical
        # to what get-space returns.
        "data_sources": {
            "tables": [{"identifier": f"{catalog}.{schema}.{v}", "column_configs": column_configs(v)} for v in views]
        },
        "instructions": {
            "text_instructions": [{"id": stable_id("instructions"), "content": [INSTRUCTIONS]}],
        },
    }


def _cli(args: list[str]) -> dict:
    out = subprocess.run(["databricks", *args, "-o", "json"], check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else {}


def deploy(space: dict) -> str:
    serialized = json.dumps(space)
    space_id = os.environ.get("DATABRICKS_GENIE_SPACE_ID")
    if space_id:
        _cli(["genie", "update-space", space_id, "--json", json.dumps({"serialized_space": serialized})])
        print(f"updated Genie space {space_id}")
        return space_id
    user = _cli(["current-user", "me"])["userName"]
    parent = f"/Workspace/Users/{user}/thelook"
    subprocess.run(["databricks", "workspace", "mkdirs", parent], check=True)
    created = _cli(
        [
            "genie",
            "create-space",
            "--json",
            json.dumps(
                {
                    "warehouse_id": os.environ["DATABRICKS_WAREHOUSE_ID"],
                    "title": TITLE,
                    "description": DESCRIPTION,
                    "parent_path": parent,
                    "serialized_space": serialized,
                }
            ),
        ]
    )
    space_id = created["space_id"]
    print(f"created Genie space {space_id}: add DATABRICKS_GENIE_SPACE_ID={space_id} to .env")
    return space_id


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--write", action="store_true", help="Only write genie/thelook_certified_kpis.json")
    args = p.parse_args(argv)
    space = build_space()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(space, indent=2) + "\n")
    print(f"wrote {OUT.relative_to(REPO)}")
    if not args.write:
        space_id = deploy(space)
        host = os.environ.get("DATABRICKS_HOST", "").removeprefix("https://")
        print(f"open: https://{host}/genie/rooms/{space_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
