"""The query_case sandbox accepts read-only SELECTs and rejects everything else (D13)."""

import pytest

from app.agent.sandbox import run_query
from app.agent.snapshot import write_snapshot


@pytest.fixture
def snap(tmp_path):
    tables = {
        "ledger": [{"id": "L-1", "date": "2026-03-01", "counterparty": "A", "reference": "R1",
                    "amount": "100.00", "currency": "USD", "fx_rate": "", "account": "X"}],
        "bank": [{"id": f"B-{i}", "date": "2026-03-01", "description": "d", "amount": f"{i}.00",
                  "currency": "USD", "account": "X"} for i in range(250)],
        "ledger_history": [],
    }
    return write_snapshot(tmp_path / "s.sqlite", tables)


def q(path, sql, params=(), seconds=2.0):
    return run_query(path, sql, list(params), max_rows=200, seconds=seconds)


def test_select_with_params_and_functions(snap):
    r = q(snap, "SELECT id, ABS(CAST(amount AS REAL) - ?) AS diff FROM bank WHERE id = ?", [5, "B-7"])
    assert r["rows"] == [["B-7", 2.0]] and r["truncated"] is False


def test_cte_and_sum_are_allowed(snap):
    r = q(snap, "WITH x AS (SELECT amount FROM bank) SELECT ROUND(SUM(CAST(amount AS REAL)), 2) FROM x")
    assert "error" not in r


def test_results_are_capped_at_200_rows(snap):
    r = q(snap, "SELECT id FROM bank")
    assert r["row_count"] == 200 and r["truncated"] is True


@pytest.mark.parametrize("sql", [
    "INSERT INTO bank (id) VALUES ('B-x')",
    "DELETE FROM bank",
    "PRAGMA query_only=OFF",
    "ATTACH DATABASE 'other.db' AS o",
    "SELECT name FROM sqlite_master",
    "SELECT load_extension('x')",
    "SELECT randomblob(10)",
    "SELECT 1; DELETE FROM bank",
    "WITH x AS (SELECT 1) DELETE FROM bank",
])
def test_rejects_non_read_or_unapproved(snap, sql):
    r = q(snap, sql)
    assert r["error"].startswith("rejected"), r
    assert q(snap, "SELECT COUNT(*) FROM bank")["rows"] == [[250]]  # nothing changed


def test_runaway_query_hits_the_deadline(snap):
    sql = "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT MAX(n) FROM r"
    assert q(snap, sql, seconds=0.2)["error"].startswith("timeout")
