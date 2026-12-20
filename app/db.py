"""SQLite audit log (DECISIONS.md D3, D18). Stdlib sqlite3, plain SQL.

One append-only table. Every step is a new row: bot_result -> agent_suggestion -> human_decision,
plus skill_decision (D35): a person approving or rejecting a skill version, or a version being
superseded; its ledger_id is "skill:<name>". Triggers make UPDATE and DELETE fail.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("bot_result", "agent_suggestion", "human_decision", "skill_decision")

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    ledger_id TEXT NOT NULL,
    kind      TEXT NOT NULL CHECK (kind IN ('bot_result', 'agent_suggestion', 'human_decision', 'skill_decision')),
    actor     TEXT NOT NULL,
    payload   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    table = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'audit_log'").fetchone()[0]
    if "skill_decision" not in table:  # an append-only log is never rewritten, so no migration
        conn.close()
        raise RuntimeError(f"{path} was created before D35 and cannot hold skill decisions. "
                           "Start a new log: make demo resets it, or delete the file.")
    return conn


def append(conn, ledger_id, kind, actor, payload):
    """Add one event and return its id."""
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO audit_log (ts, ledger_id, kind, actor, payload) VALUES (?, ?, ?, ?, ?)",
            (ts, ledger_id, kind, actor, json.dumps(payload)))
    return cur.lastrowid


def to_event(row):
    return {**dict(row), "payload": json.loads(row["payload"])}


def events(conn, ledger_id=None):
    """All events, oldest first; optionally for one ledger item."""
    if ledger_id is None:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id")
    else:
        rows = conn.execute("SELECT * FROM audit_log WHERE ledger_id = ? ORDER BY id", (ledger_id,))
    return [to_event(r) for r in rows]


def latest(conn, ledger_id, kind):
    """The newest event of one kind for one item, or None."""
    row = conn.execute(
        "SELECT * FROM audit_log WHERE ledger_id = ? AND kind = ? ORDER BY id DESC LIMIT 1",
        (ledger_id, kind)).fetchone()
    return to_event(row) if row else None


def has_source(conn, ledger_id, kind, source_hash):
    """True if this exact source record was already imported (keeps imports idempotent)."""
    row = conn.execute(
        "SELECT 1 FROM audit_log WHERE ledger_id = ? AND kind = ? "
        "AND json_extract(payload, '$.source_hash') = ?", (ledger_id, kind, source_hash)).fetchone()
    return row is not None
