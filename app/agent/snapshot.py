"""Build one read-only SQLite snapshot per ledger item (DECISIONS.md D13).

Only columns on the allowlists below are copied. Anything else in the source files (task ids,
labels, expected answers) is dropped here and never reaches the agent.
"""

import csv
import sqlite3
from datetime import date, timedelta
from pathlib import Path

LEDGER_COLUMNS = ["id", "date", "counterparty", "reference", "amount", "currency", "fx_rate", "account"]
BANK_COLUMNS = ["id", "date", "description", "amount", "currency", "account"]
HISTORY_COLUMNS = ["id", "date", "reference"]

SCHEMA = {
    "ledger": LEDGER_COLUMNS,
    "bank": BANK_COLUMNS,
    "ledger_history": HISTORY_COLUMNS,
}


def read_rows(path, columns):
    """Read a CSV and keep only the allowlisted columns, as raw strings."""
    with open(path, newline="") as f:
        return [{c: row.get(c, "") for c in columns} for row in csv.DictReader(f)]


def parse_date(text):
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def in_window(row, account, center, days):
    """Same account and within +-days of center (inclusive). Unparseable dates are kept."""
    if row["account"] != account:
        return False
    d = parse_date(row["date"])
    return d is None or abs((d - center).days) <= days


def select_rows(target, ledger, bank, days):
    """Return the rows for each snapshot table, for one target ledger row."""
    account, center = target["account"], parse_date(target["date"])
    if center is None:  # no usable anchor date: only the target itself
        return {"ledger": [target], "bank": [], "ledger_history": []}
    history = [
        {c: r[c] for c in HISTORY_COLUMNS}
        for r in ledger
        if r["account"] == account and r["id"] != target["id"]
        and (d := parse_date(r["date"])) is not None and d < center
    ]
    return {
        "ledger": [r for r in ledger if r["id"] == target["id"] or in_window(r, account, center, days)],
        "bank": [r for r in bank if in_window(r, account, center, days)],
        "ledger_history": history,
    }


def write_snapshot(path, tables):
    """Write the tables to a fresh SQLite file. All values are stored as raw text."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    with conn:
        for name, columns in SCHEMA.items():
            cols = ", ".join(f"{c} TEXT" for c in columns)
            conn.execute(f"CREATE TABLE {name} ({cols})")
            marks = ", ".join("?" for _ in columns)
            conn.executemany(
                f"INSERT INTO {name} VALUES ({marks})",
                [[row[c] for c in columns] for row in tables[name]],
            )
    conn.close()
    return path


def build_snapshot(target, ledger, bank, path, days):
    """Select and write the snapshot. Returns {table: rows} for Python-side validation."""
    tables = select_rows(target, ledger, bank, days)
    write_snapshot(path, tables)
    return tables
