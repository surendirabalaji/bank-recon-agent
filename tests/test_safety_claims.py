"""The three safety claims made in the README and on the demo home page, checked end to end.

1. The AI's SQL cannot write to ledger or bank data.
2. Every row the AI cites was returned as a table row by one of its queries, or provided by Python
   (the target row, approved-skill evidence) and labelled as such (D35).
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
    assert any("B-1 was never returned as a table row" in e for n in result["validation_notes"] for e in n["errors"])


def test_a_row_returned_by_a_query_can_be_cited_and_is_labelled_retrieved(tmp_path):
    result = run(tmp_path, [tool_call(1, "SELECT id, amount FROM bank WHERE id = 'B-1'"), final(FEE_ANSWER)])[0]
    assert result["answer"]["escalation_reason"] is None and result["validation_notes"] == []
    assert result["cited_rows"] == {"B-1": "retrieved by agent", "L-1": "provided by Python"}
    assert result["scratchpad"][0]["returned_row_ids"] == ["B-1"]


@pytest.mark.parametrize("sql", [
    "SELECT 'B-1' AS id",                                    # a literal
    "SELECT ? AS id",                                        # a parameter (sent as 'B-1' below)
    "SELECT 'B-' || '1' AS id",                              # built from pieces
    "SELECT description FROM bank WHERE id = 'B-1' UNION SELECT 'B-1'",  # a real read plus a literal id
])
def test_an_id_that_was_not_read_from_an_id_column_does_not_count(tmp_path, sql):
    replies = [tool_call(1, sql, ["B-1"] if "?" in sql else []), final(FEE_ANSWER), final(FEE_ANSWER)]
    result = run(tmp_path, replies)[0]
    assert result["scratchpad"][0]["returned_row_ids"] == []
    assert result["answer"]["escalation_reason"] == "validation_failed"


@pytest.mark.parametrize("sql", [
    "SELECT * FROM bank WHERE id IN ('B-1', 'B-2') ORDER BY id",
    "SELECT b.id FROM bank b JOIN ledger l ON b.account = l.account WHERE l.id = 'L-1' AND b.id = 'B-1'",
    "WITH x AS (SELECT id, amount FROM bank) SELECT id FROM x WHERE id = 'B-1' GROUP BY id",
])
def test_filtering_and_joining_on_id_still_retrieves_real_rows(tmp_path, sql):
    result = run(tmp_path, [tool_call(1, sql), final(FEE_ANSWER)])[0]
    assert "B-1" in result["scratchpad"][0]["returned_row_ids"]
    assert result["cited_rows"]["B-1"] == "retrieved by agent"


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
    assert kinds == {"skill_decision": 4, "bot_result": 13, "agent_suggestion": 13}  # no human_decision
    assert "13 of 13 pending" in client.get("/review").get_data(as_text=True)
    assert {p: digest(p) for p in before} == before


def test_a_row_from_approved_skill_evidence_can_be_cited_but_is_labelled_provided(tmp_path):
    # L-004: skill v3 (run by Python) reports B-858 as EXACT_OUR_REFERENCE_ECHO. The agent cites B-858
    # without querying it: accepted, and recorded as provided by Python, not retrieved by the agent.
    from app.agent.skills import load_active

    (tmp_path / "bot.json").write_text(json.dumps([{"ledger_id": "L-004", "status": "Verified"}]))
    check = {"operation": "signed_sum", "currency": "USD", "claimed_result": "0.00", "description": "bank - ledger",
             "operands": [{"row_id": "B-858", "field": "amount", "sign": "+"},
                          {"row_id": "L-004", "field": "amount", "sign": "-"}]}
    dup = answer(exception_type="DUPLICATE", matched_bank_ids=["B-858"], evidence_row_ids=["L-004", "B-858"],
                 missing_evidence=[], confidence=0.9, reason="The statement repeats our reference.",
                 amount_checks=[check])
    result, _ = next(investigate_all(FakeProvider([final(dup)]), "data/demo/ledger.csv", "data/demo/bank.csv",
                                     tmp_path / "bot.json", tmp_path / "snaps", ids={"L-004"},
                                     active_skills=load_active()))
    assert result["validation_notes"] == [] and result["answer"]["exception_type"] == "DUPLICATE"
    assert result["cited_rows"] == {"B-858": "provided by Python", "L-004": "provided by Python"}
