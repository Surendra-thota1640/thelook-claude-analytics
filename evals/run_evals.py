"""Evaluate the thelook AI analyst against golden questions.

Each question in evals/golden_questions.yaml goes through headless Claude Code
(`claude -p "/thelook-analytics <question>"`) from the repo root, so the project's skill,
settings, hooks and .mcp.json all apply. The structured answer is compared with the stored
expected value (numbers: 1% relative tolerance), and every run records correctness, runtime
and the BigQuery bytes processed by the jobs it started (region-us.INFORMATION_SCHEMA.JOBS).

    uv run python evals/run_evals.py --compute-expected   # (re)compute expected values via golden SQL
    uv run python evals/run_evals.py                      # run all questions, write report
    uv run python evals/run_evals.py --only q01_revenue_2025 q07_top_country_q3_2026
    uv run python evals/run_evals.py --limit 5                 # first 5 questions (make evals LIMIT=5)

Questions run one at a time. Bytes are attributed by time window: every QUERY job in the
project created between a question's start and end counts toward it, so don't run other
BigQuery work during an eval run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parent.parent
GOLDEN = REPO / "evals" / "golden_questions.yaml"
RESULTS_DIR = REPO / "evals" / "results"
REPORT = REPO / "docs" / "eval-results.md"

PROJECT = "intricate-ward-516615-q8"
LOCATION = "US"
MAX_BYTES = 1_000_000_000  # same budget as scripts/dry_run.py
TOLERANCE = 0.01  # relative, for answer_type number

# Tools the AI analyst may use without a prompt; everything else is refused (dontAsk mode).
ALLOWED_TOOLS = [
    "Skill",
    "Read",
    "Grep",
    "Glob",
    "Bash(uv:*)",
    "Bash(cd:*)",
    "mcp__bigquery__execute_sql",
    "mcp__bigquery__list_dataset_ids",
    "mcp__bigquery__list_table_ids",
    "mcp__bigquery__get_dataset_info",
    "mcp__bigquery__get_table_info",
]
DISALLOWED_TOOLS = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent"]

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {
            "type": ["number", "string"],
            "description": "The final answer only: a plain number in the requested unit, or a name/ID.",
        },
        "explanation": {"type": "string", "description": "One or two sentences: metric, period, caveats."},
    },
    "required": ["answer"],
}

SYSTEM_APPEND = (
    "You are being evaluated non-interactively. Do not ask clarifying questions: if a term is "
    "ambiguous, use the skill's default reading and state it in the explanation. Answer with the "
    "governed data for exactly the period asked. Put only the final value in `answer`: for numbers "
    "a plain number in the requested unit (no thousands separators, no currency sign, percentages "
    "as 0-100), for names the exact value as stored, for IDs the ID."
)


# --------------------------------------------------------------------------- golden file


def load_golden(path: Path = GOLDEN) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


class _LiteralDumper(yaml.SafeDumper):
    pass


def _str_presenter(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_LiteralDumper.add_representer(str, _str_presenter)


def save_golden(golden: dict[str, Any], path: Path = GOLDEN) -> None:
    """Rewrite the golden file, keeping its leading comment block."""
    header = _leading_comments(path.read_text())
    body = yaml.dump(golden, Dumper=_LiteralDumper, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(header + body)


def _leading_comments(text: str) -> str:
    lines = []
    for line in text.splitlines(keepends=True):
        if not line.startswith("#"):
            break
        lines.append(line)
    return "".join(lines)


# --------------------------------------------------------------------------- comparison


def parse_number(value: Any) -> float | None:
    """Parse a model answer such as 1234.5, '1,234.5', '12.3%', '+12.3 %' or '1 234 SEK'."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).replace(",", "").replace("\u00a0", "").replace(" ", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text)
    return float(match.group()) if match else None


def is_correct(answer_type: str, expected: Any, actual: Any, tolerance: float = TOLERANCE) -> bool:
    if actual is None or expected is None:
        return False
    if answer_type == "number":
        got, want = parse_number(actual), float(expected)
        if got is None:
            return False
        if want == 0:
            return abs(got) <= tolerance
        return abs(got - want) <= tolerance * abs(want)
    if answer_type == "id":
        got = parse_number(actual)
        return got is not None and int(got) == int(expected)
    # text
    return str(actual).strip().strip(".").casefold() == str(expected).strip().casefold()


# --------------------------------------------------------------------------- BigQuery


def bq_client():
    from google.cloud import bigquery

    return bigquery.Client(project=PROJECT, location=LOCATION)


def compute_expected(golden: dict[str, Any], only: set[str] | None) -> None:
    """Dry-run then run every golden SQL; store the answer in the golden file."""
    from google.cloud import bigquery

    client = bq_client()
    now = datetime.now(UTC).replace(microsecond=0).isoformat()
    for q in golden["questions"]:
        if only and q["id"] not in only:
            continue
        dry = client.query(q["sql"], job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        if dry.total_bytes_processed > MAX_BYTES:
            raise SystemExit(f"{q['id']}: golden SQL would process {dry.total_bytes_processed:,} bytes (> 1 GB)")
        rows = list(client.query(q["sql"]).result())
        if len(rows) != 1:
            raise SystemExit(f"{q['id']}: golden SQL returned {len(rows)} rows, expected 1")
        value = rows[0]["answer"]
        if q["answer_type"] == "number":
            value = float(value)
        elif q["answer_type"] == "id":
            value = int(value)
        else:
            value = str(value)
        q["expected"] = value
        q["expected_computed_at"] = now
        print(f"{q['id']:<40} {value}")
    save_golden(golden)


def bytes_by_window(windows: dict[str, tuple[datetime, datetime]], settle_seconds: int = 15) -> dict[str, dict]:
    """Sum QUERY jobs per question window from region-us.INFORMATION_SCHEMA.JOBS."""
    from google.cloud import bigquery

    if not windows:
        return {}
    time.sleep(settle_seconds)  # JOBS can lag a few seconds behind job completion
    sql = f"""
        with jobs as (
            select job_id, creation_time, total_bytes_processed, total_bytes_billed
            from `{PROJECT}.region-us.INFORMATION_SCHEMA.JOBS`
            where creation_time between @min_ts and @max_ts  -- partition pruning
                and job_type = 'QUERY'
                and coalesce(statement_type, '') != 'SCRIPT'  -- scripts' child jobs are counted instead
        )
        select
            w.id,
            count(j.job_id) as jobs,
            coalesce(sum(j.total_bytes_processed), 0) as bytes_processed,
            coalesce(sum(j.total_bytes_billed), 0) as bytes_billed
        from unnest(@windows) as w
        left join jobs as j on j.creation_time between w.start_ts and w.end_ts
        group by w.id
    """
    params = [
        bigquery.StructQueryParameter(
            "w",
            bigquery.ScalarQueryParameter("id", "STRING", qid),
            bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", start),
            bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", end),
        )
        for qid, (start, end) in windows.items()
    ]
    starts = [s for s, _ in windows.values()]
    ends = [e for _, e in windows.values()]
    config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("windows", "STRUCT", params),
            bigquery.ScalarQueryParameter("min_ts", "TIMESTAMP", min(starts)),
            bigquery.ScalarQueryParameter("max_ts", "TIMESTAMP", max(ends)),
        ]
    )
    rows = bq_client().query(sql, job_config=config).result()
    return {r["id"]: dict(r.items()) for r in rows}


# --------------------------------------------------------------------------- AI analyst


@dataclass
class Result:
    id: str
    question: str
    answer_type: str
    expected: Any
    actual: Any = None
    explanation: str = ""
    correct: bool = False
    runtime_s: float = 0.0
    cost_usd: float | None = None
    num_turns: int | None = None
    bq_jobs: int | None = None
    bytes_processed: int | None = None
    bytes_billed: int | None = None
    error: str = ""
    started_at: str = ""
    ended_at: str = ""


def ask_copilot(question: str, unit: str, model: str | None, timeout: int, budget_usd: float) -> dict[str, Any]:
    prompt = f"/thelook-analytics {question} (Answer unit: {unit}.)"
    cmd = [
        "claude",
        "-p",
        prompt,
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(ANSWER_SCHEMA),
        "--append-system-prompt",
        SYSTEM_APPEND,
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        *ALLOWED_TOOLS,
        "--disallowedTools",
        *DISALLOWED_TOOLS,
        "--no-session-persistence",
        "--max-budget-usd",
        str(budget_usd),
    ]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        tail = (proc.stderr or proc.stdout)[-500:]
        raise RuntimeError(f"claude exited {proc.returncode} without JSON output: {tail}") from exc


def extract_answer(payload: dict[str, Any]) -> tuple[Any, str]:
    structured = payload.get("structured_output")
    if isinstance(structured, dict) and "answer" in structured:
        return structured["answer"], structured.get("explanation", "")
    # Fallback: the result text may itself be the JSON object.
    text = payload.get("result") or ""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and "answer" in obj:
            return obj["answer"], obj.get("explanation", "")
    except json.JSONDecodeError:
        pass
    return None, text[-500:]


def run_question(q: dict[str, Any], args: argparse.Namespace) -> Result:
    result = Result(id=q["id"], question=q["question"], answer_type=q["answer_type"], expected=q.get("expected"))
    start = datetime.now(UTC)
    t0 = time.monotonic()
    try:
        payload = ask_copilot(q["question"], q.get("unit", ""), args.model, args.timeout, args.budget_usd)
        result.actual, result.explanation = extract_answer(payload)
        result.cost_usd = payload.get("total_cost_usd")
        result.num_turns = payload.get("num_turns")
        if payload.get("is_error"):
            result.error = str(payload.get("subtype") or payload.get("result") or "error")[:300]
    except subprocess.TimeoutExpired:
        result.error = f"timeout after {args.timeout}s"
    except RuntimeError as exc:
        result.error = str(exc)[:300]
    result.runtime_s = round(time.monotonic() - t0, 1)
    end = datetime.now(UTC)
    result.started_at, result.ended_at = start.isoformat(), end.isoformat()
    result.correct = is_correct(q["answer_type"], q.get("expected"), result.actual)
    return result


# --------------------------------------------------------------------------- reporting


def human_bytes(n: int | None) -> str:
    if n is None:
        return "n/a"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    raise AssertionError("unreachable")


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def write_report(results: list[Result], meta: dict[str, Any], path: Path = REPORT) -> None:
    n = len(results)
    correct = sum(r.correct for r in results)
    runtimes = sorted(r.runtime_s for r in results)
    total_bytes = sum(r.bytes_processed or 0 for r in results)
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    median = runtimes[n // 2] if n else 0
    lines = [
        "# AI analyst eval results",
        "",
        "Generated by `make evals` (`evals/run_evals.py`). Do not edit by hand.",
        "",
        f"- **Run:** {meta['started_at']} UTC, model `{meta['model'] or 'default'}`, {meta['claude_version']}",
        f"- **Questions:** {n} of {meta['total_questions']} in `evals/golden_questions.yaml`"
        f"{' (partial run)' if n < meta['total_questions'] else ''}, "
        f"expected values computed {meta['expected_computed_at']}",
        f"- **Accuracy:** **{correct}/{n} ({100 * correct / n:.0f}%)**, numbers within "
        f"{TOLERANCE:.0%} relative tolerance",
        f"- **Runtime:** median {median:.0f} s, total {sum(runtimes):.0f} s",
        f"- **BigQuery:** {human_bytes(total_bytes)} processed in total (from `region-us.INFORMATION_SCHEMA.JOBS`)",
    ]
    if costs:
        lines.append(f"- **Claude cost:** ${sum(costs):.2f} total, ${sum(costs) / len(costs):.2f} per question")
    lines += [
        "",
        "| # | Question | Expected | AI analyst answer | OK | Runtime | BQ jobs | Bytes processed |",
        "|---|---|---|---|:-:|--:|--:|--:|",
    ]
    for i, r in enumerate(results, 1):
        actual = r.actual if r.actual is not None else f"_{r.error or 'no answer'}_"
        lines.append(
            f"| {i} | {_cell(r.question)} | {_cell(r.expected)} | {_cell(actual)} | "
            f"{'✅' if r.correct else '❌'} | {r.runtime_s:.0f} s | {r.bq_jobs if r.bq_jobs is not None else 'n/a'} | "
            f"{human_bytes(r.bytes_processed)} |"
        )
    misses = [r for r in results if not r.correct]
    if misses:
        lines += ["", "## Misses", ""]
        for r in misses:
            lines.append(f"- **{r.id}**: expected `{r.expected}`, got `{r.actual}`. {_cell(r.error or r.explanation)}")
    lines += [
        "",
        "## How to read this",
        "",
        "- *Expected* comes from independent SQL on the gold marts (in the golden file), not from",
        "  MetricFlow, so a miss can mean an AI analyst error **or** a semantic-layer bug.",
        "- *Bytes processed* counts every QUERY job created in the project during the question's",
        "  run (MetricFlow, `bq` and MCP toolbox queries). Dry runs aren't jobs and cost nothing.",
        "- Expected values must be recomputed (`--compute-expected`) after `make build`, because",
        "  the marts are rebuilt from a public source that changes daily.",
        "",
    ]
    path.write_text("\n".join(lines))


# --------------------------------------------------------------------------- main


def select_questions(golden: dict[str, Any], only: set[str] | None, limit: int | None) -> list[dict[str, Any]]:
    """Questions to run: those in `only` (all if None), in file order, then the first `limit`."""
    return [q for q in golden["questions"] if not only or q["id"] in only][:limit]


def _positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {value}")
    return n


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--only", nargs="+", help="Run only these question ids")
    p.add_argument(
        "--limit",
        type=_positive_int,
        metavar="N",
        help="Run only the first N questions, in file order, after --only (default: all)",
    )
    p.add_argument("--compute-expected", action="store_true", help="Recompute expected values with the golden SQL")
    p.add_argument("--model", help="Claude model for the AI analyst (default: Claude Code's default)")
    p.add_argument("--timeout", type=int, default=600, help="Seconds per question (default: %(default)s)")
    p.add_argument("--budget-usd", type=float, default=2.0, help="Max Claude spend per question")
    p.add_argument("--no-report", action="store_true", help="Don't rewrite docs/eval-results.md")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    golden = load_golden()
    only = set(args.only) if args.only else None
    if only and (unknown := only - {q["id"] for q in golden["questions"]}):
        print(f"Unknown question ids: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2

    if args.compute_expected:
        compute_expected(golden, only)
        return 0

    questions = select_questions(golden, only, args.limit)
    if missing := [q["id"] for q in questions if q.get("expected") is None]:
        print(f"No expected value for {', '.join(missing)}: run with --compute-expected first", file=sys.stderr)
        return 2

    claude_version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    started = datetime.now(UTC).replace(microsecond=0)
    results: list[Result] = []
    for i, q in enumerate(questions, 1):
        r = run_question(q, args)
        results.append(r)
        mark = "PASS" if r.correct else "FAIL"
        print(
            f"[{i:>2}/{len(questions)}] {mark} {r.id:<40} expected={r.expected!r} got={r.actual!r} "
            f"{r.runtime_s:.0f}s {r.error}",
            flush=True,
        )

    windows = {r.id: (datetime.fromisoformat(r.started_at), datetime.fromisoformat(r.ended_at)) for r in results}
    for qid, stats in bytes_by_window(windows).items():
        r = next(r for r in results if r.id == qid)
        r.bq_jobs, r.bytes_processed, r.bytes_billed = stats["jobs"], stats["bytes_processed"], stats["bytes_billed"]

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    meta = {
        "started_at": started.isoformat(),
        "model": args.model,
        "claude_version": claude_version,
        "total_questions": len(golden["questions"]),
        "expected_computed_at": min(str(q.get("expected_computed_at", "n/a")) for q in questions),
    }
    out.write_text(json.dumps({"meta": meta, "results": [asdict(r) for r in results]}, indent=2, default=str))
    if not args.no_report:
        write_report(results, meta)

    correct = sum(r.correct for r in results)
    print(f"\n{correct}/{len(results)} correct; results in {out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
