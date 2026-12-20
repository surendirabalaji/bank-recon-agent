"""Approved, applicable skills are run by Python and given as evidence; conflicts escalate (D25, D26)."""

import csv
import json

from app.agent.run import investigate_all
from app.agent.skills import load_active
from tests.agent_fakes import FakeProvider, answer, final

SKILL = {
    "title": "Statement repeats our own reference",
    "applies_when": "Ledger reference starts with OUR-.",
    "applicability_sql": "SELECT iif(substr(?, 1, 4) = 'OUR-', 1, 0) AS applies",
    "applicability_params": ["reference"],
    "sql": "SELECT id AS bank_id, iif(instr(description, ?) > 0, 'ECHO', 'OTHER') AS signal FROM bank",
    "sql_params": ["reference"],
    "evidence_requirements": ["quote both references"],
    "interpretations": [
        {"signal": "ECHO", "meaning": "own reference echoed", "suggested_exception_type": "DUPLICATE"},
        {"signal": "OTHER", "meaning": "normal", "suggested_exception_type": None}],
    "rationale": "test",
}


def write_skill(folder, version, status):
    (folder / "s").mkdir(exist_ok=True)
    (folder / "s" / f"v{version}.json").write_text(json.dumps(
        {"name": "s", "version": version, "status": status, "skill": SKILL}))


def test_only_the_newest_active_version_is_loaded(tmp_path):
    write_skill(tmp_path, 1, "rejected")
    write_skill(tmp_path, 2, "active")
    write_skill(tmp_path, 3, "tested")  # tested but not approved: never used
    assert [s["version"] for s in load_active(tmp_path)] == [2]
    write_skill(tmp_path, 3, "draft")
    write_skill(tmp_path, 1, "tested")
    (tmp_path / "s" / "v2.json").unlink()
    assert load_active(tmp_path) == []


def run_items(tmp_path, references, skills, answers=None):
    rows = [{"id": f"L-{n}", "date": "2026-03-01", "counterparty": "A", "reference": ref,
             "amount": "1.00", "currency": "USD", "fx_rate": "", "account": "X"}
            for n, ref in enumerate(references, start=1)]
    for name, data in (("ledger.csv", rows), ("bank.csv", [
            {"id": "B-1", "date": "2026-03-01", "description": "OUR-PAY-1 / A / X", "amount": "1.00",
             "currency": "USD", "account": "X"}])):
        with open(tmp_path / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    (tmp_path / "bot.json").write_text(json.dumps(
        [{"ledger_id": r["id"], "status": "Verified"} for r in rows]))
    provider = FakeProvider([final(a) for a in (answers or [answer() for _ in rows])])
    results = list(investigate_all(provider, tmp_path / "ledger.csv", tmp_path / "bank.csv",
                                   tmp_path / "bot.json", tmp_path / "snaps", None, skills,
                                   threshold=None))  # these tests are about skills, not score routing
    return [r for r, _ in results], [req["input"][0]["content"] for req in provider.requests]


def test_python_runs_the_skill_and_shows_its_signal(tmp_path):
    write_skill(tmp_path, 1, "active")
    results, messages = run_items(tmp_path, ["OUR-PAY-1", "INV-9"], load_active(tmp_path))
    assert "Python ran approved skill s v1" in messages[0]
    assert "B-1: ECHO: own reference echoed -> suggests DUPLICATE" in messages[0]
    assert "approved skill" not in messages[1]  # INV-9 does not start with OUR-: not applicable
    assert [r["skills"] for r in results] == [["s v1"], []]
    assert results[0]["skill_evidence"][0]["rows"][0]["signal"] == "ECHO"
    assert results[0]["queries_used"] == 0  # the skill run is not part of the query budget


def test_no_skills_means_no_skill_evidence(tmp_path):
    results, messages = run_items(tmp_path, ["OUR-PAY-1"], [])
    assert "approved skill" not in messages[0] and results[0]["skill_evidence"] == []


LINK = {"operation": "signed_sum", "currency": "USD", "claimed_result": "0.00", "description": "bank - ledger",
        "operands": [{"row_id": "B-1", "field": "amount", "sign": "+"},
                     {"row_id": "L-1", "field": "amount", "sign": "-"}]}
MATCH = answer(verdict="MATCH", matched_bank_ids=["B-1"], evidence_row_ids=["L-1", "B-1"],
               confidence=0.95, reason="Same amount, date, and name.", missing_evidence=[],
               amount_checks=[LINK])


def test_answer_contradicting_a_skill_signal_is_escalated(tmp_path):
    write_skill(tmp_path, 1, "active")
    # No query was run, but B-1 came back from the Python-run skill, so citing it is allowed.
    results, _ = run_items(tmp_path, ["OUR-PAY-1"], load_active(tmp_path), [MATCH])
    a = results[0]["answer"]
    assert results[0]["validation_notes"] == []
    assert (a["resolution"], a["proposed_resolution"], a["escalation_reason"], a["confidence"]) == \
        ("escalate", "auto-adjust", "skill_conflict", 0.95)
    assert results[0]["skill_conflicts"] == [
        "s v1: B-1 is ECHO (suggests DUPLICATE), but the answer says MATCH"]


def test_answer_agreeing_with_the_skill_is_not_flagged(tmp_path):
    write_skill(tmp_path, 1, "active")
    dup = MATCH | {"verdict": "EXCEPTION", "exception_type": "DUPLICATE"}
    results, _ = run_items(tmp_path, ["OUR-PAY-1"], load_active(tmp_path), [dup])
    assert results[0]["skill_conflicts"] == []
    assert results[0]["answer"]["escalation_reason"] is None
    assert results[0]["answer"]["resolution"] == "auto-adjust"  # DUPLICATE -> auto-adjust (policy)
