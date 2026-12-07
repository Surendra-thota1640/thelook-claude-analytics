"""Check that certified metrics return the same numbers on every warehouse (ADR 0004).

For each suite in scripts/parity.yml, every slice runs once per target through `mf query`,
the same path the AI analyst uses. The results are then compared row by row: the same
keys, and values within the metric's tolerance. Before anything runs, every metric marked
`certified: true` in _semantic.yml must be covered by a suite.

    uv run python scripts/parity.py              # all suites, report to docs/parity-results.md
    uv run python scripts/parity.py --suite order_metrics

BigQuery queries are dry-run first and refused over the 1 GB sandbox budget. `mf` reads
the manifest of the last `dbt parse`, so the runner parses before each target and parses
the default target (dev) again at the end, so `mf` is left pointing at it.

Exit codes: 0 all match, 1 mismatch, 2 configuration or coverage error.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
DBT_DIR = REPO / "dbt"
CONFIG = REPO / "scripts" / "parity.yml"
REPORT = REPO / "docs" / "parity-results.md"
BIGQUERY_TARGETS = {"dev", "ci", "parity"}
DEFAULT_TARGET = "dev"
EXIT_OK, EXIT_MISMATCH, EXIT_CONFIG = 0, 1, 2
MAX_EXAMPLES = 3

Row = dict[str, str]
Runner = Callable[[str, list[str], list[str], dict, Path], None]
ViewRunner = Callable[[str, list[str], list[str], dict, Path], None]
GRAIN_STEP = {"day": "1 DAY", "week": "7 DAY", "month": "1 MONTH", "quarter": "3 MONTH", "year": "1 YEAR"}


# --- configuration ---------------------------------------------------------------------


def load_config(path: Path = CONFIG) -> dict:
    cfg = yaml.safe_load(path.read_text())
    for key in ("targets", "window", "suites"):
        if key not in cfg:
            raise ValueError(f"{path}: missing {key!r}")
    if len(cfg["targets"]) < 2:
        raise ValueError("parity needs at least two targets")
    date.fromisoformat(cfg["window"]["start"])
    date.fromisoformat(cfg["window"]["end"])
    return cfg


def certified_metrics(manifest: dict) -> dict[str, str]:
    """Metric name -> owner, for metrics with meta.certified true in the dbt manifest."""
    out = {}
    for node in manifest.get("metrics", {}).values():
        meta = node.get("config", {}).get("meta", {}) or node.get("meta", {})
        if meta.get("certified") is True:
            out[node["name"]] = meta.get("owner", "")
    return out


def uncovered(certified: Sequence[str], cfg: dict) -> list[str]:
    covered = {m for suite in cfg["suites"] for m in suite["metrics"]}
    return sorted(set(certified) - covered)


def tolerance(cfg: dict, metric: str) -> Decimal:
    tol = cfg.get("tolerance", {})
    return Decimal(str(tol.get(metric, tol.get("default", 0))))


# --- comparison --------------------------------------------------------------------------


def normalize_key(value: str) -> str:
    """Make group-by values comparable across adapters (e.g. '2025-01-01T00:00:00' vs
    '2025-01-01 00:00:00')."""
    value = value.strip()
    try:
        ts = datetime.fromisoformat(value)
    except ValueError:
        return value
    return ts.date().isoformat() if ts.time() == datetime.min.time() else ts.isoformat()


def to_number(value: str | None) -> Decimal | None:
    if value is None or value.strip() == "":
        return None
    try:
        return Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {value!r}") from exc


@dataclass
class Comparison:
    metric: str
    slice: list[str]
    rows: int = 0
    max_diff: Decimal = Decimal(0)
    tolerance: Decimal = Decimal(0)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def index_rows(rows: list[Row], keys: list[str]) -> dict[tuple[str, ...], Row]:
    out: dict[tuple[str, ...], Row] = {}
    for row in rows:
        k = tuple(normalize_key(row.get(c, "")) for c in keys)
        if k in out:
            raise ValueError(f"duplicate key {k} for group-by {keys}")
        out[k] = row
    return out


def compare(rows_by_target: dict[str, list[Row]], keys: list[str], metrics: list[str], cfg: dict) -> list[Comparison]:
    """Compare every target against the first one, metric by metric."""
    targets = list(rows_by_target)
    base_name = targets[0]
    base = index_rows(rows_by_target[base_name], keys)
    results = []
    for metric in metrics:
        cmp = Comparison(metric, keys, rows=len(base), tolerance=tolerance(cfg, metric))
        for other_name in targets[1:]:
            other = index_rows(rows_by_target[other_name], keys)
            for k in sorted(base.keys() ^ other.keys()):
                where = base_name if k in base else other_name
                cmp.problems.append(f"row {k} only on {where}")
            for k in sorted(base.keys() & other.keys()):
                a, b = to_number(base[k].get(metric)), to_number(other[k].get(metric))
                if a is None and b is None:
                    continue
                if a is None or b is None:
                    cmp.problems.append(f"{k}: {base_name}={a} {other_name}={b}")
                    continue
                diff = abs(a - b)
                cmp.max_diff = max(cmp.max_diff, diff)
                if diff > cmp.tolerance:
                    cmp.problems.append(f"{k}: {base_name}={a} {other_name}={b} (diff {diff})")
        results.append(cmp)
    return results


# --- running mf --------------------------------------------------------------------------


def _load_dry_run():
    spec = importlib.util.spec_from_file_location("dry_run", REPO / "scripts" / "dry_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _env(target: str) -> dict[str, str]:
    return {**os.environ, "DBT_TARGET": target}


def dbt_parse(target: str) -> None:
    subprocess.run(
        ["uv", "run", "dbt", "parse", "--profiles-dir", ".", "-q"], cwd=DBT_DIR, env=_env(target), check=True
    )


def mf_args(metrics: list[str], group_by: list[str], window: dict) -> list[str]:
    return [
        "uv", "run", "mf", "query", "--quiet",
        "--metrics", ",".join(metrics),
        "--group-by", ",".join(group_by),
        "--start-time", window["start"],
        "--end-time", window["end"],
        "--order", ",".join(group_by),
    ]  # fmt: skip


def run_mf(target: str, metrics: list[str], group_by: list[str], window: dict, out: Path) -> None:
    """Run one query on one target into a CSV. BigQuery SQL is dry-run against the budget first."""
    args = mf_args(metrics, group_by, window)
    if target in BIGQUERY_TARGETS:
        explain = subprocess.run(
            [*args, "--explain"], cwd=DBT_DIR, env=_env(target), capture_output=True, text=True, check=True
        )
        dry_run = _load_dry_run()
        sql = dry_run.extract_sql(explain.stdout)
        scanned = dry_run.dry_run(dry_run.bigquery.Client(project=dry_run.DEFAULT_PROJECT), sql)
        if scanned > dry_run.DEFAULT_MAX_BYTES:
            raise RuntimeError(f"refusing {metrics} by {group_by}: {dry_run.human_bytes(scanned)} over budget")
    subprocess.run(
        [*args, "--csv", str(out)], cwd=DBT_DIR, env=_env(target), capture_output=True, text=True, check=True
    )


def metric_view_sql(view: str, metrics: list[str], group_by: list[str], window: dict) -> str:
    """SQL a BI tool would send to the generated metric view for one slice.

    MetricFlow widens --start-time/--end-time to whole periods of the queried time grain
    (a weekly query includes the full first and last week), so the filter does the same.
    """
    grains = [g.split("__", 1)[1] for g in group_by if g.startswith("metric_time__")]
    grain = grains[0] if grains else "day"
    if grain not in GRAIN_STEP:
        raise ValueError(f"unsupported time grain {grain!r}")
    measures = ", ".join(f"MEASURE(`{m}`) AS `{m}`" for m in metrics)
    dims = ", ".join(f"`{g}`" for g in group_by)
    start = f"DATE_TRUNC('{grain.upper()}', DATE'{date.fromisoformat(window['start'])}')"
    end = f"DATE_TRUNC('{grain.upper()}', DATE'{date.fromisoformat(window['end'])}') + INTERVAL {GRAIN_STEP[grain]}"
    return (
        f"SELECT {dims}, {measures}\nFROM {view}\n"
        f"WHERE metric_time__day >= {start} AND metric_time__day < {end}\n"
        f"GROUP BY ALL\nORDER BY ALL"
    )


def run_metric_view(view: str, metrics: list[str], group_by: list[str], window: dict, out: Path) -> None:
    """Query a Databricks metric view the way a BI tool does, into a CSV."""
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.service.sql import StatementState

    client = WorkspaceClient(profile=os.environ.get("DATABRICKS_CONFIG_PROFILE"))
    resp = client.statement_execution.execute_statement(
        statement=metric_view_sql(view, metrics, group_by, window),
        warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"],
        wait_timeout="50s",
    )
    while resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        resp = client.statement_execution.get_statement(resp.statement_id)
    if resp.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"metric view query failed: {resp.status.error.message if resp.status.error else ''}")
    rows = list(resp.result.data_array or [])
    chunk = resp.result
    while chunk.next_chunk_index is not None:
        chunk = client.statement_execution.get_statement_result_chunk_n(resp.statement_id, chunk.next_chunk_index)
        rows += chunk.data_array or []
    with out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([*group_by, *metrics])
        writer.writerows([["" if v is None else v for v in row] for row in rows])


def read_csv(path: Path) -> list[Row]:
    with path.open(newline="") as f:
        return [{k.lower(): v for k, v in row.items()} for row in csv.DictReader(f)]


# --- report ------------------------------------------------------------------------------


def render_report(results: list[Comparison], cfg: dict, certified: dict[str, str], seconds: float) -> str:
    passed = sum(r.ok for r in results)
    lines = [
        "# Parity results",
        "",
        f"Certified metrics compared across **{' vs '.join(cfg['targets'])}** "
        "(dbt targets through `mf query`; metric views through `MEASURE()` SQL), "
        f"window {cfg['window']['start']} to {cfg['window']['end']}. "
        f"Generated by `make parity` on {datetime.now(UTC):%Y-%m-%d %H:%M} UTC in {seconds:.0f} s.",
        "",
        f"**{passed}/{len(results)} checks match.**",
        "",
        "| Metric | Owner | Slice | Rows | Max diff | Tolerance | Result |",
        "|---|---|---|---:|---:|---:|---|",
    ]
    for r in results:
        verdict = "match" if r.ok else f"**MISMATCH** ({len(r.problems)})"
        lines.append(
            f"| `{r.metric}` | {certified.get(r.metric, '')} | {', '.join(r.slice)} | {r.rows} "
            f"| {r.max_diff.normalize():f} | {r.tolerance.normalize():f} | {verdict} |"
        )
    failures = [r for r in results if not r.ok]
    if failures:
        lines += ["", "## Mismatches", ""]
        for r in failures:
            lines.append(f"- `{r.metric}` by {', '.join(r.slice)}:")
            lines += [f"  - {p}" for p in r.problems[:MAX_EXAMPLES]]
            if len(r.problems) > MAX_EXAMPLES:
                lines.append(f"  - … and {len(r.problems) - MAX_EXAMPLES} more")
    return "\n".join(lines) + "\n"


# --- main --------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--config", type=Path, default=CONFIG)
    p.add_argument("--suite", action="append", help="Run only these suites (repeatable)")
    p.add_argument("--report", type=Path, default=REPORT)
    p.add_argument("--work-dir", type=Path, default=DBT_DIR / "target" / "parity")
    return p.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    runner: Runner = run_mf,
    parse: Callable[[str], None] = dbt_parse,
    view_runner: ViewRunner = run_metric_view,
) -> int:
    args = parse_args(argv)
    started = time.monotonic()
    cfg = load_config(args.config)
    targets: list[str] = cfg["targets"]
    suites = [s for s in cfg["suites"] if not args.suite or s["name"] in args.suite]

    # Coverage first: every certified metric needs a suite, or nothing runs.
    parse(DEFAULT_TARGET)
    certified = certified_metrics(json.loads((DBT_DIR / "target" / "manifest.json").read_text()))
    missing = uncovered(list(certified), cfg)
    if missing:
        print(f"certified metrics without a parity suite: {missing}", file=sys.stderr)
        return EXIT_CONFIG

    rows: dict[tuple[str, int], dict[str, list[Row]]] = {}
    args.work_dir.mkdir(parents=True, exist_ok=True)
    try:
        for target in targets:
            parse(target)
            for suite in suites:
                for i, group_by in enumerate(suite["slices"]):
                    out = args.work_dir / f"{suite['name']}_{i}_{target}.csv"
                    print(f"[{target}] {suite['name']}: {', '.join(group_by)}", file=sys.stderr)
                    runner(target, suite["metrics"], group_by, cfg["window"], out)
                    rows.setdefault((suite["name"], i), {})[target] = read_csv(out)
    finally:
        parse(DEFAULT_TARGET)  # always leave `mf` pointing at the default target

    # BI path: the generated Databricks metric views, queried with MEASURE() like a dashboard.
    mv = cfg.get("metric_views")
    sources = list(targets)
    if mv:
        sources.append(mv["name"])
        for suite in suites:
            view = f"{mv['catalog']}.{mv['schema']}.{suite['metric_view']}"
            for i, group_by in enumerate(suite["slices"]):
                out = args.work_dir / f"{suite['name']}_{i}_{mv['name']}.csv"
                print(f"[{mv['name']}] {suite['name']}: {', '.join(group_by)}", file=sys.stderr)
                view_runner(view, suite["metrics"], group_by, cfg["window"], out)
                rows[(suite["name"], i)][mv["name"]] = read_csv(out)

    results: list[Comparison] = []
    for suite in suites:
        for i, group_by in enumerate(suite["slices"]):
            by_target = {t: rows[(suite["name"], i)][t] for t in sources}
            results += compare(by_target, [g.lower() for g in group_by], suite["metrics"], cfg)

    report = render_report(results, {**cfg, "targets": sources}, certified, time.monotonic() - started)
    args.report.write_text(report)
    print(report)
    return EXIT_OK if all(r.ok for r in results) else EXIT_MISMATCH


if __name__ == "__main__":
    raise SystemExit(main())
