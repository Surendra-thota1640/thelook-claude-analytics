# Claude Code setup

This repo ships project-level Claude Code configuration in `.claude/`. It's checked in so
that everyone working with Claude here gets the same guardrails, helpers and conventions
that `CLAUDE.md` describes.

```
.claude/
  settings.json               permissions + hooks (shared, committed)
  settings.local.json         your personal overrides (git-ignored, optional)
  hooks/
    block_destructive_bq.py   PreToolUse: blocks destructive BigQuery commands
    readonly_bq_mcp.py        PreToolUse: only SELECT/WITH through the BigQuery MCP server
    lint_sql.py               PostToolUse: runs sqlfluff on edited .sql files
  agents/
    sql-reviewer.md           subagent: reviews dbt SQL
    dbt-test-writer.md        subagent: proposes tests + contracts
    cost-guard.md             subagent: dry-runs SQL against the 1 GB budget
  commands/
    new-model.md              /new-model slash command
  skills/
    thelook-analytics/        answers business questions via MetricFlow + gold marts
      SKILL.md
      reference/{metrics,tables,query_patterns}.md
.mcp.json                     project MCP servers: `bigquery` (MCP Toolbox for Databases)
mcp/bigquery-tools.yaml       toolbox config: read-only tools, allowed datasets, 1 GB cap
evals/                        golden questions + runner for the AI analyst (`make evals`)
```

Requirements: `python3` on PATH (the hooks use only the standard library), and `make setup`
already run so that `uv run sqlfluff` works.

---

## `settings.json`

### Permissions

| Rule | Effect |
|---|---|
| `Bash(uv:*)`, `Bash(dbt:*)`, `Bash(git:*)`, `Bash(make:*)` | **allow** without prompting: the day-to-day toolchain (`make build`, `uv run ...`, `git status`) |
| `Bash(bq query --dry_run:*)`, `Bash(bq query --use_legacy_sql=false --dry_run:*)` | **allow** dry-run queries only (validate SQL and estimate bytes; nothing runs or is billed) |
| `Bash(bq ls:*)`, `Bash(bq show:*)` | **allow** read-only metadata |
| `Bash(bq rm:*)`, `Bash(bq update:*)`, `Bash(bq mk --force:*)`, `Bash(bq mk -f:*)` | **deny**: deleting, altering or force-recreating datasets and tables |
| `mcp__bigquery__execute_sql`, `…__list_dataset_ids`, `…__list_table_ids`, `…__get_dataset_info`, `…__get_table_info` | **allow** the read-only BigQuery MCP tools (see [MCP](#mcp-bigquery-via-mcp-toolbox)) |
| `mcp__bigquery__analyze_contribution`, `…__forecast`, `…__ask_data_insights`, `…__search_catalog` | **deny** the toolbox tools that write (BQML models) or reach beyond the allowed datasets, in case someone switches to `--prebuilt bigquery` |

`enabledMcpjsonServers: ["bigquery"]` approves the `.mcp.json` server for everyone, so
there's no first-run prompt and headless runs (`claude -p`, the evals) can use it.

Anything not listed, including a real `bq query`, still asks for approval as usual.

Caveats:
- Rules match the **start** of the command (a prefix). `bq query --format=json --dry_run ...`
  doesn't match an allow rule and prompts instead; that's harmless. Put `--dry_run` first.
- The deny rules are prefixes too, so `bq --project_id=x rm ...` would slip past
  `Bash(bq rm:*)`. The PreToolUse hook below catches that form. `bq mk -f` is denied
  alongside `--force` because it's the same flag.
- `Bash(git:*)` allows every git command, including `push`. CLAUDE.md and Claude's own
  rules still require your go-ahead before committing or pushing. Narrow it in
  `settings.local.json` if you want a hard stop.

### Hooks

Hooks are shell commands that Claude Code runs around tool calls. They receive the tool
call as JSON on stdin. Exit code 2 means "blocked / needs attention", and the hook's
stderr is shown to Claude.

**PreToolUse, matcher `Bash` → `.claude/hooks/block_destructive_bq.py`**
- Runs before every shell command. It blocks the command (exit 2) if it contains `bq rm`,
  `DROP TABLE` or `DROP SCHEMA`: case-insensitive, any amount of whitespace, and `bq`
  global flags before `rm` included.
- This enforces the CLAUDE.md rule "ask before any destructive BQ command". Claude is told
  to explain the deletion so that *you* can run it yourself.
- It's a plain text match, so it also blocks harmless commands that mention those words
  (for example `grep "DROP TABLE"` or a commit message). Run those yourself, or reword them.
- It doesn't cover `TRUNCATE` or `DELETE`, which are DML and forbidden by the sandbox
  anyway. Extend `BLOCKED` in the script if needed.

**PostToolUse, matcher `Edit|Write` → `.claude/hooks/lint_sql.py`**
- Runs after Claude edits or writes a file. If the file is a `.sql` file, it runs sqlfluff
  on it:
  - Files under `dbt/` use the repo's `.sqlfluff` (dbt templater, BigQuery dialect, the
    same as `make lint` and pre-commit). This takes about 5 s because dbt compiles the project.
  - Other `.sql` files (ad-hoc queries) use the raw templater with the BigQuery dialect,
    since the dbt templater can only render files inside the dbt project.
  - Compiled output in `dbt/target/` and installed packages in `dbt/dbt_packages/` are skipped.
- If lint fails, the report goes back to Claude (exit 2) so it fixes the file right away,
  instead of the problem surfacing later at pre-commit.

**PreToolUse, matcher `mcp__bigquery__execute_sql` → `.claude/hooks/readonly_bq_mcp.py`**
- Every statement sent through the MCP server must start with `SELECT` or `WITH` (after
  comments and parentheses; semicolons inside string literals are ignored). Anything else,
  including `DECLARE` and `EXECUTE IMMEDIATE`, is blocked with exit 2.
- It's the third layer, behind the toolbox's own `writeMode: blocked` and `allowedDatasets`
  checks. It's deterministic and runs before any request leaves your machine.
  Tests: `scripts/tests/test_readonly_bq_mcp.py`.

To test a hook by hand:
```bash
echo '{"tool_input":{"command":"bq ls"}}' | python3 .claude/hooks/block_destructive_bq.py; echo $?
echo '{"tool_input":{"sql":"select 1"}}' | python3 .claude/hooks/readonly_bq_mcp.py; echo $?
echo '{"tool_input":{"file_path":"'$PWD'/dbt/models/gold/fct_orders.sql"}}' \
  | CLAUDE_PROJECT_DIR=$PWD python3 .claude/hooks/lint_sql.py; echo $?
```

---

## Agents (`.claude/agents/`)

Subagents run in their own context with a restricted tool set and report back. Ask for
one by name ("use the sql-reviewer agent on fct_orders") or let Claude pick based on the
`description`. All three are **read-only**: they have no Edit or Write tools, so they
propose and report, and you or the main session apply the changes.

### `sql-reviewer`
Reviews dbt models (the given files, or changed models versus `main`) for:
- **Correctness:** grain and fan-out joins, join types, null handling, NUMERIC money,
  as-of FX, net vs gross, deterministic windows.
- **CLAUDE.md rules:** no `SELECT *`, `source()` only in staging, naming prefixes,
  descriptions, gold contracts.
- **Sandbox rules:** view/table only, no incremental or DML, no `partition_by`, nothing
  destructive.
- **Cost:** it compiles and dry-runs each model through `scripts/dry_run.py`; over 1 GB is a
  blocker.

The output is findings grouped as Blocker / Should fix / Nit, each with `file:line`, a
failure scenario and a fix, then an approve / changes-requested verdict. Use it before
every PR that touches `dbt/`.

### `dbt-test-writer`
Given one model, it states the grain and key, profiles the built table cheaply (each
profiling query is dry-run first and must stay ≤ 1 GB), and proposes:
- key tests, `relationships`, `accepted_values` (with severity `warn` where the synthetic
  data may grow), `accepted_range`, and justified `not_null` tests;
- singular tests for cross-model invariants, and dbt unit tests for tricky logic;
- for gold models, a full enforced contract: `data_type` for every column, NUMERIC
  precision, constraints and the primary key.

The output is a rationale table, YAML ready to paste, and the `dbt build -s` command to
verify it. Its real profiling queries aren't pre-approved, so you'll be asked to approve
each `bq query` it runs.

### `cost-guard`
Dry-runs SQL and reports bytes against the 1 GB budget. It accepts a `.sql` file, a dbt
model (it compiles it first), a MetricFlow query (`mf query ... --explain | dry_run.py -`)
or inline SQL. The output is a table of bytes, % of budget and OK / OVER / INVALID per
query, with rewrite suggestions for anything over budget and a **safe to run** /
**do not run** verdict. It never runs queries for real and never raises the budget. It
wraps `scripts/dry_run.py` (see ADR 0002).

---

## Commands (`.claude/commands/`)

### `/new-model <model_name> [description / grain]`
Scaffolds a model following CLAUDE.md, for example
`/new-model fct_sessions one row per web session with conversion flags`.
1. Reads CLAUDE.md, ADR 0001, `dbt_project.yml` and an existing model in the target layer.
2. Works out the folder, YAML file, allowed upstreams and materialization from the prefix
   (`stg_` → staging, `int_` → silver, `fct_`/`dim_` → gold). It stops on an unknown prefix
   or a name that already exists.
3. Writes the SQL: a grain comment, explicit-column import CTEs, no `SELECT *`, `cluster_by`
   in gold and never `partition_by`.
4. Appends the YAML: descriptions, key, relationship and accepted-values tests, and for gold
   the full contract.
5. Verifies with sqlfluff, `dbt build -s <model>` and a dry run under 1 GB, then reports.
   It doesn't commit.

Its `allowed-tools` frontmatter limits it to file tools plus `uv`, `make` and read-only
`git`.

---

## Skills (`.claude/skills/`)

### `thelook-analytics`
Loads automatically when someone asks a business question about orders, revenue,
customers, products, categories, countries or channels. It puts ADR 0002 into practice:
- **Golden rules:** use only MetricFlow metrics for aggregates and gold marts for
  lookups; dry-run every query with `scripts/dry_run.py`; `LIMIT 100`; ask once if a term
  is ambiguous; never invent a metric.
- **Terminology map:** maps business words to metrics and dimensions ("sales" is
  `revenue_sek`, "new customers" is `new_customers`, "channel" is
  `customer__traffic_source`).
- **`reference/metrics.md`:** each metric's definition, grain, exclusions and pitfalls.
  It points to `_semantic.yml` and contains no formulas.
- **`reference/tables.md`:** the gold marts with their columns, types, grain and
  clustering, generated from the `_gold.yml` contracts. Regenerate it when the contracts change.
- **`reference/query_patterns.md`:** 5 tested queries (4 MetricFlow, 1 gold lookup), each
  with its dry-run size and sample output.

Keep `SKILL.md` under 80 lines; details belong in `reference/`.

---

## MCP: BigQuery via MCP Toolbox

[MCP Toolbox for Databases](https://mcp-toolbox.dev) (`googleapis/mcp-toolbox`, formerly
`genai-toolbox`) runs as a local stdio MCP server, set up in `.mcp.json`:

```bash
make toolbox          # downloads toolbox v1.18.0 (darwin/arm64) into .tools/, SHA256-verified
gcloud auth application-default login   # the toolbox uses Application Default Credentials
claude mcp list       # bigquery: ... ✔ Connected
```

`mcp/bigquery-tools.yaml` is the toolbox's own prebuilt BigQuery config
(`--prebuilt bigquery`) with these changes, because prebuilt mode has no setting for
allowed datasets:

| Setting | Value | Why |
|---|---|---|
| `project` / `location` | `intricate-ward-516615-q8` / `US` | CLAUDE.md |
| `allowedDatasets` | `thelook_dev_{gold,semantic,silver,staging}`, `thelook_bronze` | The dbt dev target writes `thelook_dev_*` (dbt appends the custom schema); there is no plain `thelook_dev` dataset. Other datasets, including `bigquery-public-data`, are rejected. |
| `writeMode` | `blocked` | `execute_sql` runs SELECT only |
| `maximumBytesBilled` | 1 GB | Same budget as `profiles.yml` and `scripts/dry_run.py` |
| tools | `execute_sql`, `list_dataset_ids`, `list_table_ids`, `get_dataset_info`, `get_table_info` | Read-only. The other four prebuilt tools are left out and denied in settings. |

Checked by hand when this was set up: reading `thelook_dev_gold` works,
`bigquery-public-data.thelook_ecommerce` is rejected (`access to dataset ... is not
allowed`), and `CREATE TABLE` is rejected (`write mode is 'blocked'`).

The `thelook-analytics` skill still rules what to query: MetricFlow for aggregates, gold
marts for lookups. The MCP server is the read-only path for those gold lookups and for
metadata. On another platform, download the matching binary from the toolbox releases
page, check its checksum, and put it at `.tools/toolbox`.

---

## Evals (`evals/`)

`make evals` runs the 20 golden questions in `evals/golden_questions.yaml` through headless
Claude Code (`claude -p "/thelook-analytics <question>"` from the repo root, so the skill,
settings, hooks and MCP server all apply) and writes `docs/eval-results.md`.

- **Expected values** come from independent SQL on the gold marts (one row, column
  `answer`), stored in the golden file. Recompute them after `make build`:
  `uv run python evals/run_evals.py --compute-expected`. The metric-backed ones were
  cross-checked against MetricFlow when they were written.
- **Correctness:** numbers within 1% relative, text case-insensitive, IDs exact. Claude
  answers through `--json-schema` structured output.
- **Bytes processed:** the sum of `total_bytes_processed` over QUERY jobs in
  `region-us.INFORMATION_SCHEMA.JOBS` created during the question's run. Questions run one
  at a time, so don't run other BigQuery work during an eval.
- **Runtime and cost:** wall-clock seconds per question, and Claude's reported cost.
- Headless runs use `--permission-mode dontAsk` with an explicit tool allowlist (skill,
  read-only file tools, `uv`, the read-only MCP tools) and deny Edit/Write/Web.
- Raw results per run go to `evals/results/<timestamp>.json` (git-ignored).
- A quick subset: `make evals LIMIT=5` (`--limit 5`: the first 5 questions in file order).
  It still rewrites `docs/eval-results.md`, which then says "partial run".
- One question: `uv run python evals/run_evals.py --only q07_top_country_q3_2026 --no-report`.

---

## Changing this setup

- Shared changes (anything everyone should get) go in `.claude/settings.json`, the agents,
  the commands and this doc, through a PR.
- Personal tweaks go in `.claude/settings.local.json`, which is git-ignored. It's merged
  over the shared file, and a deny rule in either file wins.
- Claude Code reads settings at startup. After editing hooks or permissions, restart the
  session or check them with `/hooks` and `/permissions`.
