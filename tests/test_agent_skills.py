"""Active skills reach the investigator only when approved and applicable (D25)."""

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


def run_items(tmp_path, references, skills):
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
    provider = FakeProvider([final(answer()) for _ in rows])
    results = list(investigate_all(provider, tmp_path / "ledger.csv", tmp_path / "bank.csv",
                                   tmp_path / "bot.json", tmp_path / "snaps", None, skills))
    return [r for r, _ in results], [req["input"][0]["content"] for req in provider.requests]


def test_applicable_active_skill_is_shown_with_bound_params(tmp_path):
    write_skill(tmp_path, 1, "active")
    results, messages = run_items(tmp_path, ["OUR-PAY-1", "INV-9"], load_active(tmp_path))
    assert "Approved skill s v1" in messages[0] and 'params = ["OUR-PAY-1"]' in messages[0]
    assert "ECHO: own reference echoed -> suggests DUPLICATE" in messages[0]
    assert "Approved skill" not in messages[1]  # INV-9 does not start with OUR-: not applicable
    assert [r["skills"] for r in results] == [["s v1"], []]


def test_no_skills_means_no_skill_text(tmp_path):
    results, messages = run_items(tmp_path, ["OUR-PAY-1"], [])
    assert "Approved skill" not in messages[0] and results[0]["skills"] == []
