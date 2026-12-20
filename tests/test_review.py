"""Review screen and audit log (D18): import, approve/reject, append-only history."""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from app import db
from app.agent.snapshot import write_snapshot
from app.review import create_app, import_results

LEDGER = {"id": "L-1", "date": "2026-03-02", "counterparty": "Client X", "reference": "Invoice 2041",
          "amount": "5000.00", "currency": "USD", "fx_rate": "", "account": "X"}
BANK = {"id": "B-1", "date": "2026-03-03", "description": "WIRE IN CLIENT X", "amount": "4985.00",
        "currency": "USD", "account": "X"}


def agent_result(snapshot, resolution="auto-adjust"):
    return {
        "ledger_id": "L-1", "rpa_status": "Unverified", "snapshot": str(snapshot), "latency_s": 1.0,
        "answer": {"verdict": "EXCEPTION", "exception_type": "FEE_DEDUCTION", "resolution": resolution,
                   "matched_bank_ids": ["B-1"], "confidence": 0.8,
                   "reason": "Bank received -15.00 USD less than invoiced.",
                   "evidence_row_ids": ["L-1", "B-1"], "missing_evidence": []},
        "amount_checks": [{"name": "check_1", "value": "-15.00", "currency": "USD",
                           "operation": "signed_sum", "description": "bank - ledger",
                           "claimed_result": "-15.00",
                           "operands": [{"row_id": "B-1", "field": "amount", "sign": "+"},
                                        {"row_id": "L-1", "field": "amount", "sign": "-"}]}],
        "raw_reason": "Bank received {check_1} less than invoiced.", "validation_notes": [],
        "queries_used": 1, "budget": 8,
        "scratchpad": [{"step": 1, "hypothesis": "A fee was deducted.",
                        "sql": "SELECT id FROM bank WHERE account = ?", "params": ["X"],
                        "returned_row_ids": ["B-1"], "outcome": "1 rows"}],
        "calls": [{"model": "gpt-6.2-sol", "cost_usd": 0.01}],
    }


@pytest.fixture
def setup(tmp_path):
    snap = write_snapshot(tmp_path / "L-1.sqlite", {"ledger": [LEDGER], "bank": [BANK], "ledger_history": []})
    (tmp_path / "bot.json").write_text(json.dumps(
        [{"n": 1, "ledger_id": "L-1", "account": "X", "amount": "5000.00", "status": "Unverified"}]))
    (tmp_path / "agent.json").write_text(json.dumps([agent_result(snap)]))
    app = create_app({"TESTING": True, "REVIEW_DB": str(tmp_path / "audit.db"),
                      "BOT_RESULTS": str(tmp_path / "bot.json"),
                      "AGENT_RESULTS": str(tmp_path / "agent.json")})
    conn = db.connect(app.config["REVIEW_DB"])
    import_results(conn, tmp_path / "bot.json", tmp_path / "agent.json")
    return app, conn, tmp_path, snap


def form_for(client, ledger_id="L-1"):
    """Load the item page and return the hidden fields its form would send."""
    html = client.get(f"/item/{ledger_id}").get_data(as_text=True)
    return {name: re.search(f'name="{name}" value="([^"]*)"', html).group(1)
            for name in ("csrf", "suggestion_event_id")}


def test_import_is_idempotent(setup):
    app, conn, tmp_path, _ = setup
    assert [e["kind"] for e in db.events(conn)] == ["skill_decision"] * 4 + ["bot_result", "agent_suggestion"]
    assert import_results(conn, tmp_path / "bot.json", tmp_path / "agent.json") == 0


def test_item_page_shows_reason_checks_rows_and_scratchpad(setup):
    html = setup[0].test_client().get("/item/L-1").get_data(as_text=True)
    for text in ["Bank received -15.00 USD less than invoiced.", "check_1", "WIRE IN CLIENT X",
                 "SELECT id FROM bank WHERE account = ?", "A fee was deducted.", "Approve suggestion"]:
        assert text in html


def test_approve_records_the_suggestion_as_final(setup):
    app, conn, _, _ = setup
    client = app.test_client()
    resp = client.post("/item/L-1", data=form_for(client) | {"reviewer": "Ana", "decision": "approve"})
    assert resp.status_code == 302
    d = db.latest(conn, "L-1", "human_decision")
    assert d["actor"] == "Ana" and d["payload"]["decision"] == "approve"
    assert d["payload"]["final"] == {"verdict": "EXCEPTION", "exception_type": "FEE_DEDUCTION",
                                     "resolution": "auto-adjust", "matched_bank_ids": ["B-1"]}
    assert "approved" in client.get("/review").get_data(as_text=True)


def test_reject_needs_a_valid_correction_and_note(setup):
    app, conn, _, _ = setup
    client = app.test_client()
    base = form_for(client) | {"reviewer": "Ana", "decision": "reject"}
    html = client.post("/item/L-1", data=base | {"verdict": "MATCH", "exception_type": "DUPLICATE",
                                                  "matched_bank_ids": "B-999"}).get_data(as_text=True)
    assert "A MATCH has no exception type." in html and "B-999" in html and "Say why" in html
    assert db.latest(conn, "L-1", "human_decision") is None

    client.post("/item/L-1", data=base | {"verdict": "EXCEPTION", "exception_type": "FEE_DEDUCTION",
                                          "resolution": "flag-review", "matched_bank_ids": "B-1",
                                          "note": "Fees need review here."})
    d = db.latest(conn, "L-1", "human_decision")
    assert d["payload"]["final"]["resolution"] == "flag-review"
    assert d["payload"]["note"] == "Fees need review here."


def test_post_without_csrf_token_is_refused(setup):
    app, conn, _, _ = setup
    resp = app.test_client().post("/item/L-1", data={"reviewer": "Ana", "decision": "approve"})
    assert resp.status_code == 400
    assert db.latest(conn, "L-1", "human_decision") is None


def test_audit_log_is_append_only(setup):
    conn = setup[1]
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE audit_log SET actor = 'someone else'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM audit_log")


def test_new_suggestion_reopens_the_item(setup):
    app, conn, tmp_path, snap = setup
    client = app.test_client()
    client.post("/item/L-1", data=form_for(client) | {"reviewer": "Ana", "decision": "approve"})
    (tmp_path / "agent.json").write_text(json.dumps([agent_result(snap, resolution="flag-review")]))
    assert import_results(conn, tmp_path / "bot.json", tmp_path / "agent.json") == 1
    assert "pending" in client.get("/review").get_data(as_text=True)
    assert len(db.events(conn, "L-1")) == 4  # old suggestion + decision are still in the log


def test_records_page_shows_ledger_and_bank_rows_and_is_linked(setup):
    client = setup[0].test_client()
    html = client.get("/item/L-1/records").get_data(as_text=True)
    assert 'id="row-L-1" class="target"' in html and 'id="row-B-1" class="matched"' in html
    assert "Invoice 2041" in html and "WIRE IN CLIENT X" in html and "4985.00" in html
    index = client.get("/review").get_data(as_text=True)
    assert 'href="/item/L-1/records"' in index and 'href="/item/L-1/records#row-B-1"' in index
    assert 'href="/item/L-1/records"' in client.get("/item/L-1").get_data(as_text=True)
    assert client.get("/item/L-404/records").status_code == 404


def test_rejected_decision_is_spelled_correctly(setup):
    app, _, _, _ = setup
    client = app.test_client()
    client.post("/item/L-1", data=form_for(client) | {
        "reviewer": "Ana", "decision": "reject", "verdict": "EXCEPTION", "exception_type": "FEE_DEDUCTION",
        "resolution": "flag-review", "matched_bank_ids": "B-1", "note": "n"})
    for page in ("/review", "/item/L-1"):
        html = client.get(page).get_data(as_text=True)
        assert "rejected" in html and "rejectd" not in html


def test_rates_are_shown_with_4_decimals_but_stored_exact():
    from app.agent.validate import display_value, render_reason
    rate = {"name": "check_1", "value": "0.9369240159062479", "currency": "GBP/USD", "operation": "divide",
            "operands": [{"row_id": "B-1", "field": "amount", "sign": "+"},
                         {"row_id": "L-1", "field": "amount", "sign": "+"}]}
    money = {"name": "check_2", "value": "-2000.0000", "currency": "EUR", "operation": "divide",
             "operands": [{"row_id": "L-1", "field": "amount", "sign": "+"},
                          {"row_id": "L-1", "field": "fx_rate", "sign": "+"}]}
    assert display_value(rate) == "0.9369 GBP/USD"
    assert display_value(money) == "-2,000.0000 EUR"  # money is not a rate: shown as validated
    assert render_reason("Rate {check_1}.", [rate]) == "Rate 0.9369 GBP/USD."
    assert rate["value"] == "0.9369240159062479"


def test_skill_evidence_and_conflicts_are_shown(tmp_path):
    snap = write_snapshot(tmp_path / "L-1.sqlite", {"ledger": [LEDGER], "bank": [BANK], "ledger_history": []})
    result = agent_result(snap) | {
        "skill_evidence": [{"skill": "s v2", "title": "Reference echo", "error": None,
                            "rows": [{"bank_id": "B-1", "signal": "ECHO", "meaning": "echoed",
                                      "suggests": "DUPLICATE"}]}],
        "skill_conflicts": ["s v2: B-1 is ECHO (suggests DUPLICATE), but the answer says MATCH"]}
    (tmp_path / "bot.json").write_text("[]")
    (tmp_path / "agent.json").write_text(json.dumps([result]))
    app = create_app({"TESTING": True, "REVIEW_DB": str(tmp_path / "audit.db")})
    import_results(db.connect(app.config["REVIEW_DB"]), tmp_path / "bot.json", tmp_path / "agent.json")
    html = app.test_client().get("/item/L-1").get_data(as_text=True)
    assert "Approved skill evidence" in html and "<code>ECHO</code>" in html
    assert "Conflict: s v2: B-1 is ECHO" in html


def test_review_code_never_reads_the_answer_key():
    for path in [*Path("app/review").glob("*.py"), Path("app/db.py")]:
        assert "answer_key" not in path.read_text(), path


def test_item_page_shows_the_routing_score_with_its_parts_and_confidence_only_as_a_side_note(tmp_path):
    # #7 / D29: Python's routing score decides escalation, so the page leads with it and its four
    # parts; the model's own confidence is a small secondary line.
    snap = write_snapshot(tmp_path / "L-1.sqlite", {"ledger": [LEDGER], "bank": [BANK], "ledger_history": []})
    scored = agent_result(snap, resolution="escalate")
    scored["answer"] |= {"score": 0.8125, "confidence": 0.99, "escalation_reason": "below_threshold"}
    scored["score_parts"] = {"validation": 1.0, "skill_agreement": 1.0, "query_coverage": 0.25, "sum_check": 1.0}
    (tmp_path / "bot.json").write_text("[]")
    (tmp_path / "agent.json").write_text(json.dumps([scored]))
    app = create_app({"TESTING": True, "REVIEW_DB": str(tmp_path / "audit.db")})
    import_results(db.connect(app.config["REVIEW_DB"]), tmp_path / "bot.json", tmp_path / "agent.json")
    html = app.test_client().get("/item/L-1").get_data(as_text=True)

    section = html[html.index('id="routing-score"'):html.index('id="model-confidence"')]
    assert "<strong>0.81</strong>" in section and "below, sent to a person" in section
    for label, value in [("Validation", "1"), ("Skill agreement", "1"), ("Query coverage", "0.25"), ("Sum check", "1")]:
        assert re.search(rf"<td>{label}</td><td class=\"num\">{re.escape(value)}</td>", section), label
    confidence = html[html.index('id="model-confidence"'):]
    assert "<small>Model's own confidence: 0.99 (recorded only" in confidence
    assert "<label>Confidence</label>" not in html  # no longer a headline field


def test_item_page_shows_the_d34_field_comparison_and_its_own_cut_off(tmp_path):
    # D34: the score has a fifth part (field agreement) and the fields behind it are listed.
    from app.agent import config

    snap = write_snapshot(tmp_path / "L-1.sqlite", {"ledger": [LEDGER], "bank": [BANK], "ledger_history": []})
    scored = agent_result(snap)
    scored["answer"] |= {"score": 0.1306, "escalation_reason": "below_threshold"}
    scored["score_parts"] = {"validation": 1.0, "skill_agreement": 1.0, "query_coverage": 0.25, "sum_check": 1.0,
                             "field_agreement": 0.0}
    scored["score_version"] = "d34"
    scored["score_fields"] = {"pointed": ["COUNTERPARTY_MISMATCH"],
                              "features": {"row": True, "date_delta_days": 0, "payee": "exact",
                                           "bank_code": "different", "reference": "cp_convention",
                                           "currency": "same", "amount_difference": "0.00"}}
    (tmp_path / "bot.json").write_text("[]")
    (tmp_path / "agent.json").write_text(json.dumps([scored]))
    app = create_app({"TESTING": True, "REVIEW_DB": str(tmp_path / "audit.db")})
    import_results(db.connect(app.config["REVIEW_DB"]), tmp_path / "bot.json", tmp_path / "agent.json")
    html = app.test_client().get("/item/L-1").get_data(as_text=True)

    section = html[html.index('id="routing-score"'):html.index('id="model-confidence"')]
    assert re.search(r"<td>Field agreement</td><td class=\"num\">0</td>", section)
    assert f"threshold {config.load_routing('d34')['threshold']}" in section
    fields = html[html.index('id="field-features"'):]
    assert "points to\n      COUNTERPARTY_MISMATCH" in fields
    assert "<td>Bank code in description vs account</td><td class=\"num\">different</td>" in fields


def test_item_page_without_a_score_says_so(setup):
    html = setup[0].test_client().get("/item/L-1").get_data(as_text=True)
    assert "No routing score: this suggestion was recorded before Python routing" in html
    assert "Model's own confidence: 0.80" in html
