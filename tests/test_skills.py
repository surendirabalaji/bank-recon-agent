"""Stage C pieces, offline (no API): cases, simulated reviewer, skill tests, approval gate."""

import json
from datetime import datetime

import pytest

from app.skills import __main__ as cli
from app.skills.cases import rpa_status, sample, write_case
from app.skills.check import evaluate_skill, static_errors
from app.skills.reviewer import review
from app.skills.writer import SkillDraft


def item(task_id, exception_type, ledger_ref, statement_ref, amount="100.00", statement=True):
    led = {"ref": ledger_ref, "amount": amount, "ccy": "USD", "value_date": datetime(2026, 3, 1),
           "counterparty": "BANKX", "beneficiary": "ACME", "fx_rate": None}
    st = {"ref": statement_ref, "amount": amount, "ccy": "USD", "value_date": "2026-03-01",
          "counterparty": "BANKX", "beneficiary": "ACME", "fx_rate": None} if statement else None
    return {"task_id": task_id, "ledger": led, "statement": st,
            "expected": {"verdict": "EXCEPTION" if exception_type else "MATCH",
                         "exception_type": exception_type, "severity": "LOW",
                         "explanation": "SECRET-EXPLANATION", "resolution": "auto-adjust"}}


# A hand-written skill with the same shape the writer produces (not the drafted one).
SKILL = SkillDraft(
    title="Statement repeats our own reference",
    applies_when="The ledger has a reference.",
    applicability_sql="SELECT iif(length(?) > 0, 1, 0) AS applies",
    applicability_params=["reference"],
    sql="SELECT id AS bank_id, iif(instr(description, ?) > 0, 'own_ref', 'other_ref') AS signal FROM bank",
    sql_params=["reference"],
    evidence_requirements=["the bank description"],
    interpretations=[
        {"signal": "own_ref", "meaning": "our own reference echoed", "suggested_exception_type": "DUPLICATE"},
        {"signal": "other_ref", "meaning": "a different reference", "suggested_exception_type": None}],
    rationale="test")


def test_write_case_keeps_the_label_out_of_the_case_files(tmp_path):
    case = write_case(item("recon-1", "DUPLICATE", "OUR-PAY-1", "OUR-PAY-1"), tmp_path / "c")
    files = "".join(p.read_text() for p in (tmp_path / "c").iterdir())
    assert "DUPLICATE" not in files and "SECRET-EXPLANATION" not in files and "recon-1" not in files
    assert case["expected"] == {"verdict": "EXCEPTION", "exception_type": "DUPLICATE"}
    assert json.loads((tmp_path / "c" / "bot.json").read_text())[0]["status"] == "Verified"


def test_rpa_status_needs_exactly_one_same_amount_row():
    led = {"amount": "5.00", "account": "X"}
    assert rpa_status(led, [{"amount": "5.00", "account": "X"}]) == "Verified"
    assert rpa_status(led, [{"amount": "5.00", "account": "X"}] * 2) == "Unverified"
    assert rpa_status(led, [{"amount": "5.00", "account": "Y"}]) == "Unverified"


def test_sample_is_reproducible_and_skips_excluded():
    items = [item(f"recon-{n}", None, "R", "R") for n in range(10)]
    a = sample(items, {"MATCH": 3}, 7, {"recon-1"})
    assert [i["task_id"] for i in a] == [i["task_id"] for i in sample(items, {"MATCH": 3}, 7, {"recon-1"})]
    assert "recon-1" not in {i["task_id"] for i in a} and len(a) == 3


def test_reviewer_marks_right_and_wrong(tmp_path):
    case = write_case(item("recon-1", "DUPLICATE", "OUR-PAY-1", "OUR-PAY-1"), tmp_path / "c")
    wrong = review(case, {"answer": {"verdict": "MATCH", "exception_type": None, "reason": "ok"}})
    right = review(case, {"answer": {"verdict": "EXCEPTION", "exception_type": "DUPLICATE", "reason": "dup"}})
    assert (wrong["status"], right["status"]) == ("wrong", "right")
    assert wrong["correct"]["exception_type"] == "DUPLICATE"
    assert wrong["reviewer"] == "simulated (TRAIN answer key)"


def test_evaluate_skill_reports_pass_rates(tmp_path):
    pos = [write_case(item(f"p{n}", "DUPLICATE", f"OUR-PAY-{n}", f"OUR-PAY-{n}"), tmp_path / f"p{n}")
           for n in range(3)]
    neg = [write_case(item("n0", None, "OUR-PAY-7", "CP-PAY-7"), tmp_path / "n0"),
           write_case(item("n1", "FIELD_CORRUPTION", "OUR-PAY-8", "OUR-PAY-8"), tmp_path / "n1")]
    report = evaluate_skill(SKILL, pos, neg, "DUPLICATE", str(tmp_path))
    assert report["positive_pass_rate"] == 1.0
    assert report["counterexample_pass_rate"] == 0.5  # n1 echoes our ref but is not a duplicate
    assert report["passed"] is False
    assert [r["task_id"] for r in report["counterexample"] if not r["passed"]] == ["n1"]


def test_hard_coded_literals_and_unknown_signals_fail(tmp_path):
    hard = SKILL.model_copy(update={"sql": SKILL.sql.replace("?", "'OUR-PAY-000564'"), "sql_params": []})
    assert static_errors(hard) == ["sql hard-codes the literal 'OUR-PAY-000564'"]
    odd = SKILL.model_copy(update={"sql": "SELECT id AS bank_id, 'weird' AS signal FROM bank", "sql_params": []})
    case = write_case(item("p", "DUPLICATE", "OUR-1", "OUR-1"), tmp_path / "p")
    r = evaluate_skill(odd, [case], [], "DUPLICATE", str(tmp_path))["positive"][0]
    assert not r["passed"] and "without an interpretation" in r["error"]


def test_static_check_reads_each_literal_separately():
    # Regression: the first version matched from one literal's closing quote to the next opening
    # quote, so ordinary SQL between literals was reported as a hard-coded value.
    sql = ("SELECT iif(substr(?,1,4)='OUR-' AND length(?)>8 AND x GLOB '[0-9]', 'a', 'b') AS signal, "
           "date(d,'+0 days') FROM bank")
    ok = SKILL.model_copy(update={"sql": sql})
    assert static_errors(ok) == []
    leaked = SKILL.model_copy(update={"sql": "SELECT 'x' AS signal FROM bank WHERE id = 'B-858'"})
    assert static_errors(leaked) == ["sql hard-codes the literal 'B-858'"]


def test_approve_refuses_a_version_that_failed_tests(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "SKILLS_DIR", tmp_path)
    monkeypatch.setenv("REVIEW_DB", str(tmp_path / "audit.db"))
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "v1.json").write_text(json.dumps({"tests": {"passed": False}, "status": "draft"}))
    with pytest.raises(SystemExit):
        cli.approve("s", 1, "Ana")
    assert json.loads((tmp_path / "s" / "v1.json").read_text())["status"] == "draft"


def test_a_no_type_signal_must_not_read_as_a_match():
    # D29: v2 said "normal settlement reference"; the agent read it as MATCH and stopped checking.
    for words in ("This is the normal settlement relationship.", "References match.", "Matched pair."):
        leaky = SKILL.model_copy(update={"interpretations": [
            SKILL.interpretations[0], SKILL.interpretations[1].model_copy(update={"meaning": words})]})
        assert len(static_errors(leaky)) == 1 and "implies a match" in static_errors(leaky)[0]
    fine = SKILL.model_copy(update={"interpretations": [SKILL.interpretations[0], SKILL.interpretations[1]
        .model_copy(update={"meaning": "Reference consistent; other fields still need checking (no MISMATCH implied)."})]})
    assert static_errors(fine) == []


def test_approve_needs_a_passing_agent_test_when_the_skill_has_one(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "SKILLS_DIR", tmp_path)
    monkeypatch.setenv("REVIEW_DB", str(tmp_path / "audit.db"))
    (tmp_path / "reference-convention").mkdir()
    path = tmp_path / "reference-convention" / "v9.json"
    path.write_text(json.dumps({"name": "reference-convention", "tests": {"passed": True}, "status": "draft",
                                "agent_tests": {"passed": False}}))
    with pytest.raises(SystemExit):
        cli.approve("reference-convention", 9, "Ana")
    assert cli.status_after_tests(json.loads(path.read_text())) == "draft"
    path.write_text(json.dumps({"name": "reference-convention", "tests": {"passed": True}, "status": "draft",
                                "agent_tests": {"passed": True}}))
    cli.approve("reference-convention", 9, "Ana")
    assert json.loads(path.read_text())["status"] == "active"


def test_approving_a_new_version_supersedes_the_old_one_and_logs_both(tmp_path, monkeypatch):
    # D35: approving v2 marks the active v1 superseded; both decisions go into the append-only audit log.
    from app import db

    monkeypatch.setattr(cli, "SKILLS_DIR", tmp_path)
    monkeypatch.setenv("REVIEW_DB", str(tmp_path / "audit.db"))
    (tmp_path / "s").mkdir()
    for v, status in ((1, "active"), (2, "draft")):
        (tmp_path / "s" / f"v{v}.json").write_text(json.dumps({"name": "s", "version": v, "status": status,
                                                                "tests": {"passed": True}}))
    cli.approve("s", 2, "Ana")
    v1 = json.loads((tmp_path / "s" / "v1.json").read_text())
    assert (v1["status"], v1["superseded_by"]) == ("superseded", 2)
    events = [(e["ledger_id"], e["kind"], e["actor"], e["payload"]["version"], e["payload"]["decision"])
              for e in db.events(db.connect(tmp_path / "audit.db"))]
    assert events == [("skill:s", "skill_decision", "Ana", 2, "approve"),
                      ("skill:s", "skill_decision", "Ana", 1, "supersede")]
    cli.reject("s", 2, "Ana", "changed my mind")
    assert db.latest(db.connect(tmp_path / "audit.db"), "skill:s", "skill_decision")["payload"]["decision"] == "reject"


def test_importing_skill_history_into_a_fresh_log_is_idempotent(tmp_path):
    # The real version files: v1 rejected, v2 approved then superseded by v3, v3 approved.
    from app import db
    from app.skills.audit import import_decisions

    conn = db.connect(tmp_path / "audit.db")
    assert import_decisions(conn) == 4 and import_decisions(conn) == 0
    log = [(e["payload"]["version"], e["payload"]["decision"], e["actor"]) for e in db.events(conn)]
    assert log == [(1, "reject", "suren"), (2, "approve", "Suren"), (3, "approve", "Suren"), (2, "supersede", "Suren")]
    with __import__("pytest").raises(Exception):
        conn.execute("DELETE FROM audit_log")  # still append-only
