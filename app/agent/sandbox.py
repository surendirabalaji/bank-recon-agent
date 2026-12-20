"""Run one model-written SQL query against a case snapshot, read-only (DECISIONS.md D13).

ShadowSnapshot (D35) answers "which rows did this query return as real table rows?": the same query
runs on a hidden in-memory copy whose id columns carry a secret tag, so only an id read from an id
column comes back tagged. A literal such as SELECT 'B-1' comes back untagged.
"""

import re
import secrets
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
    if not Path(snapshot_path).is_file():
        return {"error": "sql error: snapshot not found"}
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    try:
        return _execute(conn, sql, params, max_rows, seconds)
    finally:
        conn.close()


def _execute(conn, sql, params, max_rows, seconds):
    """Run one checked SELECT on an open connection, with the authorizer, row cap and deadline."""
    head = strip_comments(sql).split(None, 1)
    if not head or head[0].upper() not in {"SELECT", "WITH"}:
        return {"error": "rejected: only a single SELECT (or WITH ... SELECT) is allowed"}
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
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)

    return {
        "columns": columns,
        "rows": [list(r) for r in rows[:max_rows]],
        "row_count": min(len(rows), max_rows),
        "truncated": len(rows) > max_rows,
    }


TAG = "\x1f"  # separates an id from the secret tag in the shadow copy (a control character)


def untag(value):
    return value.split(TAG, 1)[0] if isinstance(value, str) else value


def _tagged_order(a, b):
    """Collation for shadow id columns: compare ids as if the tag were not there."""
    a, b = untag(a), untag(b)
    return (a > b) - (a < b)


class ShadowSnapshot:
    """In-memory copy of a snapshot whose id columns hold "<id><TAG><secret>" (D35).

    Comparisons on id (=, IN, ORDER BY, GROUP BY) ignore the tag through the TAGGED collation, so
    WHERE id = 'B-1' still finds the row. LIKE, substr() or an explicit COLLATE on id do not ignore
    it; such a query returns fewer tagged ids, so the check errs on the strict side. The secret is
    random per investigation and never shown to the model, so it cannot be typed as a literal.
    """

    def __init__(self, snapshot_path):
        self.secret = secrets.token_hex(8)
        self.conn = sqlite3.connect(":memory:")
        self.conn.create_collation("TAGGED", _tagged_order)
        source = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
        try:
            for (table,) in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                columns = [c[1] for c in source.execute(f"PRAGMA table_info({table})")]
                defs = ", ".join(f"{c} TEXT COLLATE TAGGED" if c == "id" else f"{c} TEXT" for c in columns)
                self.conn.execute(f"CREATE TABLE {table} ({defs})")
                rows = [tuple(f"{v}{TAG}{self.secret}" if c == "id" and v is not None else v
                              for c, v in zip(columns, row))
                        for row in source.execute(f"SELECT {', '.join(columns)} FROM {table}")]
                if rows:
                    self.conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(columns))})", rows)
            self.conn.commit()
        finally:
            source.close()

    def table_row_ids(self, sql, params, max_rows, seconds):
        """Ids this query returns read from an id column (sorted); [] if the query fails here."""
        result = _execute(self.conn, sql, params, max_rows, seconds)
        suffix = TAG + self.secret
        return sorted({v[:-len(suffix)] for row in result.get("rows", []) for v in row
                       if isinstance(v, str) and v.endswith(suffix)})

    def close(self):
        self.conn.close()
