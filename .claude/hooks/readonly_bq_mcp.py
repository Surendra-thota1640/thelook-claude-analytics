#!/usr/bin/env python3
"""PreToolUse hook (mcp__bigquery__execute_sql): allow only read-only SQL.

Third layer behind the toolbox's `writeMode: blocked` and `allowedDatasets`
(mcp/bigquery-tools.yaml): every statement must start with SELECT or WITH (after comments
and opening parentheses). Exit code 2 blocks the call and shows stderr to Claude.
See docs/claude-setup.md.
"""

from __future__ import annotations

import json
import re
import sys

_COMMENTS = re.compile(r"--[^\n]*|#[^\n]*|/\*.*?\*/", re.DOTALL)
_STRINGS = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_READ_ONLY_START = re.compile(r"^\(*\s*(select|with)\b", re.IGNORECASE)


def statements(sql: str) -> list[str]:
    """Split SQL into statements, ignoring comments and semicolons inside string literals."""
    sql = _STRINGS.sub("''", sql)
    sql = _COMMENTS.sub(" ", sql)
    return [s.strip() for s in sql.split(";") if s.strip()]


def violation(sql: str) -> str | None:
    stmts = statements(sql)
    if not stmts:
        return "empty SQL"
    for stmt in stmts:
        if not _READ_ONLY_START.match(stmt):
            return stmt.split(None, 1)[0].upper()
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0  # not our input; never block on a parse problem
    sql = (payload.get("tool_input") or {}).get("sql") or ""
    bad = violation(sql)
    if bad:
        print(
            f"Blocked by .claude/hooks/readonly_bq_mcp.py: the BigQuery MCP server is read-only "
            f"(found '{bad}'). Only SELECT/WITH statements are allowed. CLAUDE.md: sandbox tier, no DML; "
            "ask the user before any destructive command.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
