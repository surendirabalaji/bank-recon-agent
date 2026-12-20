"""Run one model-written SQL query against a case snapshot, read-only (DECISIONS.md D13)."""

import re
import sqlite3
import time
from pathlib import Path

ALLOWED_TABLES = {"ledger", "bank", "ledger_history"}
ALLOWED_FUNCTIONS = {
    "abs", "round", "sum", "total", "count", "min", "max", "avg",
    "lower", "upper", "length", "substr", "substring", "instr", "replace", "trim", "ltrim", "rtrim",
    "coalesce", "ifnull", "nullif", "iif", "typeof", "like", "glob", "group_concat",
    "date", "julianday", "strftime", "printf", "format",
}
ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                   sqlite3.SQLITE_RECURSIVE}


def authorizer(action, arg1, arg2, db_name, trigger):
    """Allow only SELECTs that read snapshot tables and call allowlisted functions."""
    if action not in ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and arg1 not in ALLOWED_TABLES:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and arg2.lower() not in ALLOWED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def strip_comments(sql):
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql).strip()


def run_query(snapshot_path, sql, params, max_rows, seconds):
    """Return {"columns", "rows", "row_count", "truncated"} or {"error": ...}."""
    head = strip_comments(sql).split(None, 1)
    if not head or head[0].upper() not in {"SELECT", "WITH"}:
        return {"error": "rejected: only a single SELECT (or WITH ... SELECT) is allowed"}

    if not Path(snapshot_path).is_file():
        return {"error": "sql error: snapshot not found"}
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.set_authorizer(authorizer)
        deadline = time.monotonic() + seconds
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        cursor = conn.execute(sql, params)
        rows = cursor.fetchmany(max_rows + 1)
        columns = [d[0] for d in cursor.description or []]
    except sqlite3.ProgrammingError as e:  # e.g. more than one statement
        return {"error": f"rejected: {e}"}
    except sqlite3.Error as e:
        msg = str(e)
        if msg == "interrupted":
            return {"error": f"timeout: query exceeded {seconds} seconds"}
        if "not authorized" in msg or "prohibited" in msg:
            return {"error": f"rejected: {msg}"}
        return {"error": f"sql error: {msg}"}
    finally:
        conn.close()

    return {
        "columns": columns,
        "rows": [list(r) for r in rows[:max_rows]],
        "row_count": min(len(rows), max_rows),
        "truncated": len(rows) > max_rows,
    }
