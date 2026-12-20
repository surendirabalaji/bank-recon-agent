"""The three safety claims made in the README and on the demo home page, checked end to end.

1. The AI's SQL cannot write to ledger or bank data.
2. Every row the AI cites appeared in what it was shown (see the known gap below).
3. Nothing becomes a final decision without a person's approval.
"""

import hashlib
import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from app import db
from app.agent.run import investigate_all
from app.agent.snapshot import build_snapshot, read_rows, BANK_COLUMNS, LEDGER_COLUMNS
from tests.agent_fakes import FakeProvider, answer, final, tool_call
from tests.test_agent_loop import FEE_ANSWER, run
from tests.test_demo_home import client, post, wait  # noqa: F401 (client is a fixture)

WRITES = [
    "INSERT INTO bank (id) VALUES ('B-x')",
    "UPDATE bank SET amount = '0.00'",
    "DELETE FROM ledger",
    "DROP TABLE bank",
    "CREATE TABLE notes (x)",
    "REPLACE INTO ledger (id) VALUES ('L-001')",
    "WITH x AS (SELECT 1) UPDATE bank SET amount = '0.00'",
    "VACUUM INTO 'copy.sqlite'",
]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path):
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY id").fetchall()
                for t in ("ledger", "bank", "ledger_history")}
    finally:
        conn.close()


# ---- 1. the AI's SQL cannot write -------------------------------------------------------------

def test_every_write_the_model_tries_is_rejected_and_no_data_changes(tmp_path):
    ledger_csv, bank_csv = tmp_path / "ledger.csv", tmp_path / "bank.csv"
    shutil.copy("data/demo/ledger.csv", ledger_csv)
    shutil.copy("data/demo/bank.csv", bank_csv)
    before = {p: digest(p) for p in (ledger_csv, bank_csv)}
    (tmp_path / "bot.json").write_text(json.dumps([{"ledger_id": "L-003", "status": "Unverified"}]))

    replies = [tool_call(n, sql) for n, sql in enumerate(WRITES, start=1)] + [final(answer())]
    result, _ = next(investigate_all(FakeProvider(replies), ledger_csv, bank_csv, tmp_path / "bot.json",
                                     tmp_path / "snaps", ids={"L-003"}))

    assert [s["outcome"].split(":")[0] for s in result["scratchpad"]] == ["rejected"] * len(WRITES)
    assert {p: digest(p) for p in (ledger_csv, bank_csv)} == before  # the source data
    ledger = read_rows(ledger_csv, LEDGER_COLUMNS)
    target = next(r for r in ledger if r["id"] == "L-003")
    build_snapshot(target, ledger, read_rows(bank_csv, BANK_COLUMNS), tmp_path / "fresh.sqlite", 30)
    assert dump(result["snapshot"]) == dump(tmp_path / "fresh.sqlite")  # the AI's own copy
    assert not Path("copy.sqlite").exists() and not (tmp_path / "copy.sqlite").exists()


# ---- 2. every cited row was shown to the AI ---------------------------------------------------

def test_a_cited_row_that_no_query_returned_is_rejected(tmp_path):
    cites_b1 = final(FEE_ANSWER)
    result = run(tmp_path, [tool_call(1, "SELECT id FROM ledger"), cites_b1, cites_b1])[0]
    assert result["answer"]["escalation_reason"] == "validation_failed"
    assert any("B-1 never appeared in a query result" in e for n in result["validation_notes"] for e in n["errors"])


def test_a_row_returned_by_a_query_can_be_cited(tmp_path):
    result = run(tmp_path, [tool_call(1, "SELECT id, amount FROM bank WHERE id = 'B-1'"), final(FEE_ANSWER)])[0]
    assert result["answer"]["escalation_reason"] is None and result["validation_notes"] == []


@pytest.mark.xfail(strict=True, reason="KNOWN GAP: 'seen' means the row id appeared anywhere in a query "
                   "result, so selecting the id as a literal counts as seeing the row. Not yet fixed.")
def test_selecting_a_row_id_as_a_literal_does_not_count_as_seeing_the_row(tmp_path):
    result = run(tmp_path, [tool_call(1, "SELECT 'B-1' AS id"), final(FEE_ANSWER), final(FEE_ANSWER)])[0]
    assert result["answer"]["escalation_reason"] == "validation_failed"


# ---- 3. nothing is final without a person ----------------------------------------------------

def test_only_the_review_page_writes_a_human_decision():
    writers = [str(p) for p in Path("app").rglob("*.py")
               if re.search(r"append\([^)]*\"human_decision\"", p.read_text())]
    assert writers == ["app/review/__init__.py"]


def test_the_whole_demo_flow_records_no_decision_and_changes_no_data(client, tmp_path):  # noqa: F811
    before = {p: digest(p) for p in ("data/demo/ledger.csv", "data/demo/bank.csv")}
    post(client, "/demo/run/bot/replay")
    assert wait("bot").ok
    post(client, "/demo/run/agent/replay")
    assert wait("agent").ok
    conn = db.connect(tmp_path / "output" / "audit.db")
    kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM audit_log GROUP BY kind").fetchall())
    assert kinds == {"bot_result": 13, "agent_suggestion": 13}  # no human_decision
    assert "13 of 13 pending" in client.get("/review").get_data(as_text=True)
    assert {p: digest(p) for p in before} == before
