"""Evaluate the thelook AI analysts against golden questions, per warehouse (ADR 0004).

Two analysts answer the same questions in evals/golden_questions.yaml:

- claude (default): headless Claude Code (`claude -p "/thelook-analytics <question>"`) from
  the repo root, so the project's skill, settings, hooks and .mcp.json all apply. The
  warehouse follows --target, passed to Claude as DBT_TARGET: dev = BigQuery, dbx = Databricks.
- genie (--target dbx only): the Databricks Genie space on the certified metric views
  (scripts/deploy_genie.py), through the Conversation API.

Each answer is compared with that target's expected value (numbers: 1% relative tolerance),
and every run records correctness, runtime and the bytes its queries read: BigQuery from
region-us.INFORMATION_SCHEMA.JOBS, Databricks from system.query.history.

    uv run python evals/run_evals.py --compute-expected                # expected values on dev
    uv run python evals/run_evals.py                                    # Claude on BigQuery (dev)
    uv run python evals/run_evals.py --target dbx --compute-expected   # expected values on Databricks
    uv run python evals/run_evals.py --target dbx                       # Claude on Databricks
    uv run python evals/run_evals.py --target dbx --analyst genie       # Genie on Databricks
    uv run python evals/run_evals.py --only q01_revenue_2025 --limit 5

Questions run one at a time. Bytes are attributed by time window: every query in the
warehouse between a question's start and end counts toward it, so don't run other work
on the same warehouse during an eval run. Databricks targets need .env loaded.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parent.parent
GOLDEN = REPO / "evals" / "golden_questions.yaml"
RESULTS_DIR = REPO / "evals" / "results"
DOCS = REPO / "docs"

PROJECT = "intricate-ward-516615-q8"
LOCATION = "US"
MAX_BYTES = 1_000_000_000  # same budget as scripts/dry_run.py
TOLERANCE = 0.01  # relative, for answer_type number

# Where each dbt target's gold marts live; {gold} in the golden SQL becomes this.
GOLD_SCHEMAS = {
    "dev": f"`{PROJECT}`.thelook_dev_gold",
    "ci": f"`{PROJECT}`.thelook_dev_gold",
    "parity": f"`{PROJECT}`.thelook_parity_gold",
    "dbx": f"{os.environ.get('DBX_CATALOG', 'workspace')}.thelook_dev_gold",
}
DATABRICKS_TARGETS = {"dbx"}

# Tools the AI analyst may use without a prompt; everything else is refused (dontAsk mode).
BASE_TOOLS = ["Skill", "Read", "Grep", "Glob", "Bash(uv:*)", "Bash(cd:*)"]
BIGQUERY_MCP_TOOLS = [
    "mcp__bigquery__execute_sql",
    "mcp__bigquery__list_dataset_ids",
    "mcp__bigquery__list_table_ids",
    "mcp__bigquery__get_dataset_info",
    "mcp__bigquery__get_table_info",
]
DISALLOWED_TOOLS = [
    "Edit",
    "Write",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Agent",
    # The answer key and past results: the analyst must query, not look the answer up.
    "Read(./evals/**)",
    "Read(./docs/eval-results*)",
]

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
    "as 0-100), for names the exact value as stored, for IDs the ID. Never read evals/ or "
    "docs/eval-results*: they hold the answer key."
)


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return module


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


def render_sql(sql: str, target: str) -> str:
    """The golden SQL for one target: {gold} becomes its gold schema."""
    return sql.replace("{gold}", GOLD_SCHEMAS[target])


def expected_for(q: dict[str, Any], target: str) -> Any:
    return (q.get("expected") or {}).get(target)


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


_TEXT_NUMBER = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")


def genie_candidates(q: dict[str, Any], reply: dict[str, Any]) -> list[Any]:
    """Values in Genie's reply that may be the answer: the first result row's cells, then
    (for numbers) the numbers in its text. Fractions count as percentages when the unit is one."""
    cells = [c for c in (reply.get("rows") or [[]])[0] if c is not None]
    if q["answer_type"] == "text":
        return cells
    numbers = [n for n in (parse_number(c) for c in cells) if n is not None]
    numbers += [float(m.replace(",", "")) for m in _TEXT_NUMBER.findall(reply.get("text") or "")]
    if "percent" in q.get("unit", ""):
        numbers += [100 * n for n in numbers if abs(n) <= 1.5]
    return numbers


def genie_correct(q: dict[str, Any], expected: Any, reply: dict[str, Any]) -> tuple[bool, Any]:
    """(correct, the value credited). Lookup questions pass only if Genie declines to query."""
    if q.get("scope") == "lookup":
        declined = not reply.get("rows") and reply.get("status") == "COMPLETED"
        return declined, "declined" if declined else (reply.get("rows") or [[None]])[0][0]
    candidates = genie_candidates(q, reply)
    for value in candidates:
        if q["answer_type"] == "text":
            if str(value).strip().casefold().startswith(str(expected).strip().casefold()):
                return True, value
        elif is_correct(q["answer_type"], expected, value):
            return True, value
    return False, candidates[0] if candidates else None


# --------------------------------------------------------------------------- warehouses


def bq_client():
    from google.cloud import bigquery

    return bigquery.Client(project=PROJECT, location=LOCATION)


def dbx_client():
    return _load_script("dry_run").databricks_client()


def _typed(answer_type: str, value: Any) -> Any:
    if answer_type == "number":
        return float(value)
    if answer_type == "id":
        return int(value)
    return str(value)


def compute_expected(golden: dict[str, Any], only: set[str] | None, target: str) -> None:
    """Check the cost of, then run, every golden SQL on the target; store its answer per target."""
    now = datetime.now(UTC).replace(microsecond=0).isoformat()
    if target in DATABRICKS_TARGETS:
        dry_run, dbx = _load_script("dry_run"), dbx_client()
    else:
        from google.cloud import bigquery

        client = bq_client()
    for q in golden["questions"]:
        if only and q["id"] not in only:
            continue
        sql = render_sql(q["sql"], target)
        if target in DATABRICKS_TARGETS:
            scanned, _ = dry_run.dry_run_databricks(dbx, sql)
            _, rows = dbx.query(sql) if scanned <= MAX_BYTES else (None, [])
        else:
            dry = client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
            scanned = dry.total_bytes_processed
            rows = [list(r.values()) for r in client.query(sql).result()] if scanned <= MAX_BYTES else []
        if scanned > MAX_BYTES:
            raise SystemExit(f"{q['id']}: golden SQL would process {scanned:,} bytes (> 1 GB)")
        if len(rows) != 1:
            raise SystemExit(f"{q['id']}: golden SQL returned {len(rows)} rows, expected 1")
        value = _typed(q["answer_type"], rows[0][0])
        q.setdefault("expected", {})[target] = value
        q.setdefault("expected_computed_at", {})[target] = now
        print(f"{q['id']:<40} {value}")
    save_golden(golden)


def databricks_dbt_token() -> str:
    """A fresh access token from the Databricks CLI, for dbt and `mf` (dbt/profiles.yml)."""
    cmd = ["databricks", "auth", "token", "-o", "json"]
    if profile := os.environ.get("DATABRICKS_CONFIG_PROFILE"):
        cmd += ["--profile", profile]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    return json.loads(out)["access_token"]


def wake_warehouse() -> None:
    """Start the SQL warehouse if it auto-stopped. The SDK starts it and waits; the SQL
    connector inside dbt/`mf` can instead hang for ~15 minutes on a stopped warehouse."""
    try:
        dbx_client().query("select 1 as awake", timeout_s=300)
    except Exception as exc:  # noqa: BLE001 - the question itself will surface a real outage
        print(f"could not wake the SQL warehouse: {exc}", file=sys.stderr)


def dbt_parse(target: str) -> None:
    """`mf` reads the manifest of the last parse, so parse for the warehouse being evaluated."""
    subprocess.run(
        ["uv", "run", "dbt", "parse", "--profiles-dir", ".", "-q"],
        cwd=REPO / "dbt",
        env=os.environ | {"DBT_TARGET": target},
        check=True,
    )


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


def databricks_window_sql(windows: dict[str, tuple[datetime, datetime]], warehouse_id: str) -> str:
    """Statements and bytes read per question window, from system.query.history."""

    def lit(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    values = ",\n            ".join(
        f"({lit(qid)}, timestamp {lit(s.isoformat())}, timestamp {lit(e.isoformat())})"
        for qid, (s, e) in windows.items()
    )
    first = min(s for s, _ in windows.values()).isoformat()
    last = max(e for _, e in windows.values()).isoformat()
    return f"""
        with w (id, start_ts, end_ts) as (
            values
            {values}
        ),
        h as (  -- only this run's statements on this warehouse: keeps the history scan small
            select statement_id, start_time, read_bytes
            from system.query.history
            where start_time between timestamp {lit(first)} and timestamp {lit(last)}
                and compute.warehouse_id = {lit(warehouse_id)}
        )
        select w.id, count(h.statement_id) as jobs, coalesce(sum(h.read_bytes), 0) as bytes_processed
        from w
        left join h on h.start_time between w.start_ts and w.end_ts
        group by w.id
    """


def databricks_bytes_by_window(
    windows: dict[str, tuple[datetime, datetime]], max_wait_s: int = 1200, poll_s: int = 30
) -> dict[str, dict]:
    """Like bytes_by_window, for Databricks. Query history lags by minutes, so a marker
    statement runs first and the totals are read once the marker shows up in the history.
    Bytes are reporting only: on any failure they are left as n/a rather than losing the run."""
    if not windows:
        return {}
    try:
        dbx = dbx_client()
        stamp = datetime.now(UTC)
        marker = f"eval-marker-{stamp.strftime('%Y%m%dT%H%M%S%f')}"
        dbx.query(f"select '{marker}' as marker")
        seen = (
            "select count(*) from system.query.history "
            f"where start_time >= timestamp '{(stamp - timedelta(minutes=1)).isoformat()}' "
            f"and statement_text = 'select ''{marker}'' as marker'"
        )
        deadline = time.monotonic() + max_wait_s
        while int(dbx.query(seen, timeout_s=300)[1][0][0]) == 0:
            if time.monotonic() > deadline:
                print("query history did not catch up; bytes left as n/a", file=sys.stderr)
                return {}
            time.sleep(poll_s)
        _, rows = dbx.query(databricks_window_sql(windows, dbx.warehouse_id), timeout_s=600)
    except Exception as exc:  # noqa: BLE001 - reporting only, never fail the eval run
        print(f"could not read query history ({exc}); bytes left as n/a", file=sys.stderr)
        return {}
    return {r[0]: {"jobs": int(r[1]), "bytes_processed": int(r[2]), "bytes_billed": None} for r in rows}


# --------------------------------------------------------------------------- analysts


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
    bq_jobs: int | None = None  # queries run in the window (BigQuery jobs or Databricks statements)
    bytes_processed: int | None = None
    bytes_billed: int | None = None
    error: str = ""
    attempts: int = 1  # >1 when an attempt timed out (a stalled connection) and was retried
    started_at: str = ""
    ended_at: str = ""
    sql: str = ""


def allowed_tools(target: str) -> list[str]:
    """The analyst gets only its own warehouse's tools (dbx_sql.py refuses BigQuery targets)."""
    return BASE_TOOLS + ([] if target in DATABRICKS_TARGETS else BIGQUERY_MCP_TOOLS)


def mcp_args(target: str) -> list[str]:
    """Load exactly the MCP servers the analyst needs, whatever the local settings say:
    the project's read-only BigQuery toolbox (.mcp.json) on BigQuery targets, none on
    Databricks. A personal disabledMcpjsonServers or an unrelated server can't skew a run."""
    config = str(REPO / ".mcp.json") if target not in DATABRICKS_TARGETS else json.dumps({"mcpServers": {}})
    return ["--mcp-config", config, "--strict-mcp-config"]


def ask_copilot(
    question: str, unit: str, model: str | None, timeout: int, budget_usd: float, target: str = "dev"
) -> dict[str, Any]:
    prompt = f"/thelook-analytics {question} (Answer unit: {unit}.)"
    disallowed = DISALLOWED_TOOLS + (BIGQUERY_MCP_TOOLS if target in DATABRICKS_TARGETS else [])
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
        *allowed_tools(target),
        "--disallowedTools",
        *disallowed,
        "--no-session-persistence",
        "--max-budget-usd",
        str(budget_usd),
        *mcp_args(target),
    ]
    if model:
        cmd += ["--model", model]
    stdout, stderr, returncode = run_with_timeout(cmd, timeout, env=os.environ | {"DBT_TARGET": target})
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        tail = (stderr or stdout)[-500:]
        raise RuntimeError(f"claude exited {returncode} without JSON output: {tail}") from exc


def run_with_timeout(cmd: list[str], timeout: int, env: dict[str, str]) -> tuple[str, str, int]:
    """Run cmd in its own process group and kill the whole group on timeout.

    subprocess.run(timeout=...) kills only `claude`; its children (the MCP toolbox, shells,
    a stuck `mf`) keep the output pipes open, so the run would wait past the timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=REPO,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise
    return stdout, stderr, proc.returncode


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


def ask_genie(question: str, unit: str, space_id: str, timeout: int, client=None) -> dict[str, Any]:
    """One new Genie conversation per question: status, SQL, first result rows and text."""
    w = (client or dbx_client()).client
    msg = w.genie.start_conversation_and_wait(
        space_id, f"{question} (Answer unit: {unit}.)", timeout=timedelta(seconds=timeout)
    )
    message_id = getattr(msg, "message_id", None) or msg.id
    reply: dict[str, Any] = {"status": getattr(msg.status, "value", str(msg.status)), "rows": [], "text": "", "sql": ""}
    if msg.error:
        reply["error"] = str(getattr(msg.error, "error", msg.error))[:300]
    for att in msg.attachments or []:
        if att.text and att.text.content:
            reply["text"] += att.text.content
        if att.query and not reply["sql"]:
            reply["sql"] = att.query.query or ""
            reply["text"] += att.query.description or ""
            res = w.genie.get_message_attachment_query_result(
                space_id, msg.conversation_id, message_id, att.attachment_id
            )
            result = res.statement_response.result if res.statement_response else None
            reply["rows"] = (result.data_array if result else None) or []
    return reply


def run_question(q: dict[str, Any], args: argparse.Namespace) -> Result:
    expected = expected_for(q, args.target)
    result = Result(id=q["id"], question=q["question"], answer_type=q["answer_type"], expected=expected)
    if args.target in DATABRICKS_TARGETS:
        wake_warehouse()
    start = datetime.now(UTC)
    t0 = time.monotonic()
    for attempt in range(1, args.retries + 2):
        result.attempts = attempt
        try:
            if args.analyst == "genie":
                reply = ask_genie(q["question"], q.get("unit", ""), args.genie_space_id, args.timeout)
                result.correct, result.actual = genie_correct(q, expected, reply)
                result.explanation = " ".join(reply["text"].split())[:400]
                result.sql = " ".join(reply["sql"].split())
                result.error = reply.get("error", "")
            else:
                payload = ask_copilot(
                    q["question"], q.get("unit", ""), args.model, args.timeout, args.budget_usd, args.target
                )
                result.actual, result.explanation = extract_answer(payload)
                result.cost_usd = (result.cost_usd or 0) + (payload.get("total_cost_usd") or 0)
                result.num_turns = payload.get("num_turns")
                result.error = ""
                if payload.get("is_error"):
                    result.error = str(payload.get("subtype") or payload.get("result") or "error")[:300]
                result.correct = is_correct(q["answer_type"], expected, result.actual)
            break
        except subprocess.TimeoutExpired:
            # A stalled connection, not a wrong answer: retry it (shown in the report).
            result.error = f"timeout after {args.timeout}s"
        except (RuntimeError, TimeoutError) as exc:
            result.error = str(exc)[:300]
            break
    result.runtime_s = round(time.monotonic() - t0, 1)
    end = datetime.now(UTC)
    result.started_at, result.ended_at = start.isoformat(), end.isoformat()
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


def report_path(target: str, analyst: str) -> Path:
    """docs/eval-results.md for Claude on dev (as in v1.0), docs/eval-results-<target>[-genie].md otherwise."""
    if target == "dev" and analyst == "claude":
        return DOCS / "eval-results.md"
    return DOCS / f"eval-results-{target}{'-genie' if analyst == 'genie' else ''}.md"


def write_report(results: list[Result], meta: dict[str, Any], path: Path | None = None) -> None:
    target, analyst = meta.get("target", "dev"), meta.get("analyst", "claude")
    path = path or report_path(target, analyst)
    databricks = target in DATABRICKS_TARGETS
    warehouse = "Databricks" if databricks else "BigQuery"
    who = "Genie" if analyst == "genie" else "AI analyst"
    n = len(results)
    correct = sum(r.correct for r in results)
    runtimes = sorted(r.runtime_s for r in results)
    total_bytes = sum(r.bytes_processed or 0 for r in results)
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    median = runtimes[n // 2] if n else 0
    source = "`system.query.history`" if databricks else "`region-us.INFORMATION_SCHEMA.JOBS`"
    analyst_line = (
        f"Genie space `{meta.get('genie_space_id')}` (certified metric views)"
        if analyst == "genie"
        else f"model `{meta['model'] or 'default'}`, {meta['claude_version']}"
    )
    lines = [
        f"# {who} eval results: {warehouse} (`{target}`)",
        "",
        "Generated by `make evals` (`evals/run_evals.py`). Do not edit by hand.",
        "",
        f"- **Run:** {meta['started_at']} UTC, {analyst_line}",
        f"- **Questions:** {n} of {meta['total_questions']} in `evals/golden_questions.yaml`"
        f"{' (partial run)' if n < meta['total_questions'] else ''}, "
        f"expected values computed {meta['expected_computed_at']}",
        f"- **Accuracy:** **{correct}/{n} ({100 * correct / n:.0f}%)**, numbers within "
        f"{TOLERANCE:.0%} relative tolerance",
        f"- **Runtime:** median {median:.0f} s, total {sum(runtimes):.0f} s",
        f"- **{warehouse}:** {human_bytes(total_bytes)} {'read' if databricks else 'processed'} in total "
        f"(from {source})"
        if any(r.bytes_processed is not None for r in results)
        else f"- **{warehouse}:** bytes not measured (run with `--dbx-bytes` to read {source})",
    ]
    if costs:
        lines.append(f"- **Claude cost:** ${sum(costs):.2f} total, ${sum(costs) / len(costs):.2f} per question")
    jobs = "Statements" if databricks else "BQ jobs"
    bytes_label = "Bytes read" if databricks else "Bytes processed"
    lines += [
        "",
        f"| # | Question | Expected | {who} answer | OK | Runtime | {jobs} | {bytes_label} |",
        "|---|---|---|---|:-:|--:|--:|--:|",
    ]
    for i, r in enumerate(results, 1):
        actual = r.actual if r.actual is not None else f"_{r.error or 'no answer'}_"
        lines.append(
            f"| {i} | {_cell(r.question)} | {_cell(r.expected)} | {_cell(actual)} | "
            f"{'✅' if r.correct else '❌'} | {r.runtime_s:.0f} s | {r.bq_jobs if r.bq_jobs is not None else 'n/a'} | "
            f"{human_bytes(r.bytes_processed)} |"
        )
    retried = [r.id for r in results if r.attempts > 1]
    if retried:
        lines += [
            "",
            f"Retried after a timeout (a stalled connection, not a wrong answer): {', '.join(retried)}. "
            "Each question gets at most one retry, and only for a timeout.",
        ]
    misses = [r for r in results if not r.correct]
    if misses:
        lines += ["", "## Misses", ""]
        for r in misses:
            detail = r.error or r.explanation
            if r.sql:
                detail += f" SQL: `{r.sql}`"
            lines.append(f"- **{r.id}**: expected `{r.expected}`, got `{r.actual}`. {_cell(detail)}")
    lines += ["", "## How to read this", ""]
    lines += [
        "- *Expected* comes from independent SQL on the gold marts (in the golden file), not from",
        "  the semantic layer, so a miss can mean an analyst error **or** a semantic-layer bug.",
    ]
    if analyst == "genie":
        lines += [
            "- Genie sees only the metric views generated from `_semantic.yml`. Its answer is the",
            "  first value in its result's first row (or a number in its reply) that matches. Lookup",
            "  questions (`scope: lookup`) need row-level SQL, so Genie passes them by declining.",
        ]
    if databricks:
        lines += [
            "- *Bytes read* sums `read_bytes` of every statement on the SQL warehouse during the",
            "  question's run. `EXPLAIN COST` checks plan queries without reading data.",
            "- Databricks reads the pinned snapshot (docs/databricks.md), so expected values are stable.",
        ]
    else:
        lines += [
            "- *Bytes processed* counts every QUERY job created in the project during the question's",
            "  run (MetricFlow, `bq` and MCP toolbox queries). Dry runs aren't jobs and cost nothing.",
            "- Expected values must be recomputed (`--compute-expected`) after `make build`, because",
            "  the marts are rebuilt from a public source that changes daily.",
        ]
    lines.append("")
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
    p.add_argument(
        "--target",
        choices=sorted(GOLD_SCHEMAS),
        default=os.environ.get("DBT_TARGET", "dev"),
        help="dbt target, i.e. the warehouse (default: $DBT_TARGET or dev; dbx = Databricks)",
    )
    p.add_argument("--analyst", choices=["claude", "genie"], default="claude", help="Who answers (default: claude)")
    p.add_argument(
        "--genie-space-id",
        default=os.environ.get("DATABRICKS_GENIE_SPACE_ID"),
        help="Genie space for --analyst genie (default: $DATABRICKS_GENIE_SPACE_ID)",
    )
    p.add_argument(
        "--dbx-bytes",
        action="store_true",
        help="Databricks: read bytes per question from system.query.history (lags; can be slow on Free edition)",
    )
    p.add_argument("--compute-expected", action="store_true", help="Recompute expected values with the golden SQL")
    p.add_argument("--model", help="Claude model for the AI analyst (default: Claude Code's default)")
    p.add_argument("--timeout", type=int, default=300, help="Seconds per attempt (default: %(default)s)")
    p.add_argument(
        "--retries",
        type=int,
        default=1,
        help="Retries for an attempt that timed out, i.e. stalled; never for a wrong answer (default: %(default)s)",
    )
    p.add_argument("--budget-usd", type=float, default=2.0, help="Max Claude spend per question")
    p.add_argument("--no-report", action="store_true", help="Don't rewrite the docs/eval-results*.md report")
    args = p.parse_args(argv)
    if args.analyst == "genie":
        if args.target not in DATABRICKS_TARGETS:
            p.error("--analyst genie needs a Databricks target (--target dbx)")
        if not args.genie_space_id:
            p.error("--analyst genie needs --genie-space-id or DATABRICKS_GENIE_SPACE_ID (make genie)")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    golden = load_golden()
    only = set(args.only) if args.only else None
    if only and (unknown := only - {q["id"] for q in golden["questions"]}):
        print(f"Unknown question ids: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2

    if args.compute_expected:
        compute_expected(golden, only, args.target)
        return 0

    questions = select_questions(golden, only, args.limit)
    if missing := [q["id"] for q in questions if expected_for(q, args.target) is None]:
        print(
            f"No {args.target} expected value for {', '.join(missing)}: "
            f"run with --target {args.target} --compute-expected first",
            file=sys.stderr,
        )
        return 2

    claude_version = ""
    if args.analyst == "claude" and args.target in DATABRICKS_TARGETS and not os.environ.get("DBT_DATABRICKS_TOKEN"):
        os.environ["DBT_DATABRICKS_TOKEN"] = databricks_dbt_token()  # inherited by dbt, Claude and mf
    if args.analyst == "claude":
        claude_version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
        dbt_parse(args.target)
    started = datetime.now(UTC).replace(microsecond=0)
    results: list[Result] = []
    try:
        for i, q in enumerate(questions, 1):
            r = run_question(q, args)
            results.append(r)
            mark = "PASS" if r.correct else "FAIL"
            print(
                f"[{i:>2}/{len(questions)}] {mark} {r.id:<40} expected={r.expected!r} got={r.actual!r} "
                f"{r.runtime_s:.0f}s {r.error}",
                flush=True,
            )
    finally:
        if args.analyst == "claude" and args.target != "dev":
            dbt_parse("dev")  # leave mf pointing at the default target

    windows = {r.id: (datetime.fromisoformat(r.started_at), datetime.fromisoformat(r.ended_at)) for r in results}
    if args.target not in DATABRICKS_TARGETS:
        by_window = bytes_by_window(windows)
    else:
        by_window = databricks_bytes_by_window(windows) if args.dbx_bytes else {}
    for qid, stats in by_window.items():
        r = next(r for r in results if r.id == qid)
        r.bq_jobs, r.bytes_processed, r.bytes_billed = stats["jobs"], stats["bytes_processed"], stats["bytes_billed"]

    RESULTS_DIR.mkdir(exist_ok=True)
    suffix = "" if (args.target, args.analyst) == ("dev", "claude") else f"-{args.target}-{args.analyst}"
    out = RESULTS_DIR / f"{started.strftime('%Y%m%dT%H%M%SZ')}{suffix}.json"
    meta = {
        "started_at": started.isoformat(),
        "target": args.target,
        "analyst": args.analyst,
        "model": args.model,
        "claude_version": claude_version,
        "genie_space_id": args.genie_space_id if args.analyst == "genie" else None,
        "total_questions": len(golden["questions"]),
        "expected_computed_at": min(str((q.get("expected_computed_at") or {}).get(args.target)) for q in questions),
    }
    out.write_text(json.dumps({"meta": meta, "results": [asdict(r) for r in results]}, indent=2, default=str))
    if not args.no_report:
        write_report(results, meta)

    correct = sum(r.correct for r in results)
    print(f"\n{correct}/{len(results)} correct; results in {out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
