"""Read-only SQL on Databricks for the AI analyst (ADR 0004, v2.0 M4).

The Databricks counterpart of the BigQuery MCP server's execute_sql (mcp/bigquery-tools.yaml),
with the same guarantees, enforced here before anything reaches the warehouse:

- exactly one statement, and it must be a query (SELECT / WITH / set operations), as
  parsed by sqlglot, so DDL, DML, and multi-statement tricks are refused;
- only fully qualified tables in the allowed schemas (gold marts and metric views);
- the cost guard (scripts/dry_run.py: EXPLAIN COST) must pass the 1 GB budget first;
- at most 100 rows come back.

    uv run python scripts/dbx_sql.py query.sql
    echo "select ... from workspace.thelook_dev_gold.fct_orders limit 100" | uv run python scripts/dbx_sql.py -

Only for DBT_TARGET=dbx. Needs .env loaded. Exit codes: 0 ok, 1 over budget, 2 refused or invalid.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import sqlglot
from sqlglot import exp

_SPEC = importlib.util.spec_from_file_location("dry_run", Path(__file__).with_name("dry_run.py"))
dry_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dry_run)

ALLOWED_SCHEMAS = ("thelook_dev_gold", "thelook_dev_metrics")
MAX_ROWS = 100
EXIT_OK, EXIT_OVER_BUDGET, EXIT_REFUSED = 0, 1, 2


class RefusedError(ValueError):
    """The SQL is not a read-only query on the allowed tables."""


def check_sql(sql: str, catalog: str, allowed_schemas: Sequence[str] = ALLOWED_SCHEMAS) -> None:
    """Raise RefusedError unless sql is one read-only query over allowed, qualified tables."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="databricks") if s is not None]
    except sqlglot.errors.ParseError as exc:
        raise RefusedError(f"cannot parse SQL: {str(exc).splitlines()[0]}") from exc
    if len(statements) != 1:
        raise RefusedError(f"expected exactly one statement, got {len(statements)}")
    stmt = statements[0]
    if not isinstance(stmt, exp.Query):
        raise RefusedError(f"only queries are allowed (SELECT / WITH), got {stmt.key.upper()}")
    for node in stmt.walk():
        if isinstance(node, exp.Insert | exp.Update | exp.Delete | exp.Merge | exp.Create | exp.Drop | exp.Alter):
            raise RefusedError(f"only queries are allowed, found {node.key.upper()}")
    ctes = {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE)}
    allowed = ", ".join(f"{catalog}.{s}" for s in allowed_schemas)
    for table in stmt.find_all(exp.Table):
        if not table.db and table.name.lower() in ctes:
            continue
        if table.catalog.lower() != catalog.lower() or table.db.lower() not in allowed_schemas:
            name = ".".join(p for p in (table.catalog, table.db, table.name) if p)
            raise RefusedError(f"table {name} is not allowed: use fully qualified tables in {allowed}")


def format_table(columns: list[str], rows: list[list]) -> str:
    cells = [columns] + [["NULL" if v is None else str(v) for v in row] for row in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(columns))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip() for r in cells]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("sql_file", help="Path to a .sql file, or '-' to read from stdin")
    p.add_argument("--catalog", default=os.environ.get("DBX_CATALOG", "workspace"))
    p.add_argument("--max-bytes", type=int, default=dry_run.DEFAULT_MAX_BYTES)
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None, dbx=None) -> int:
    args = parse_args(argv)
    target = os.environ.get("DBT_TARGET", "dev")
    if target not in dry_run.DATABRICKS_TARGETS:
        print(f"REFUSED: DBT_TARGET={target} is a BigQuery target; use the BigQuery MCP tools.", file=sys.stderr)
        return EXIT_REFUSED
    try:
        text = sys.stdin.read() if args.sql_file == "-" else Path(args.sql_file).read_text()
    except OSError as exc:
        print(f"REFUSED: cannot read {args.sql_file}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    sql = dry_run.extract_sql(text).rstrip().rstrip(";")
    try:
        check_sql(sql, args.catalog)
    except RefusedError as exc:
        print(f"REFUSED (read-only tool): {exc}", file=sys.stderr)
        return EXIT_REFUSED

    dbx = dbx or dry_run.databricks_client()
    try:
        total, _ = dry_run.dry_run_databricks(dbx, sql)
    except (dry_run.InvalidQueryError, RuntimeError) as exc:
        print(f"ERROR: query is invalid: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    if total > args.max_bytes:
        print(
            f"REFUSED: estimated {dry_run.human_bytes(total)} read exceeds the "
            f"{dry_run.human_bytes(args.max_bytes)} budget; select fewer columns or smaller tables.",
            file=sys.stderr,
        )
        return EXIT_OVER_BUDGET
    columns, rows = dbx.query(sql, row_limit=MAX_ROWS)
    print(format_table(columns, rows))
    print(f"({len(rows)} row{'s' if len(rows) != 1 else ''}; estimated {dry_run.human_bytes(total)} read)")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
