"""Human review screen for agent suggestions (DECISIONS.md D18). Flask + Jinja (D2).

The reviewer sees each Stage A suggestion with its rendered reason, Python-validated amount checks,
the cited snapshot rows, and the scratchpad, then approves or rejects it. Rejecting requires a
correction. Every step goes into the append-only audit log (app/db.py). Nothing is final until a
human decides. The answer key is never read here.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from pathlib import Path
from typing import get_args

from dotenv import load_dotenv
from flask import Flask, abort, redirect, render_template, request, session, url_for

from app import db
from app.agent import config
from app.agent.schema import ExceptionType, Resolution
from app.agent.validate import display_value, render_reason

DEFAULTS = {
    "REVIEW_DB": "output/audit.db",
    "BOT_RESULTS": "output/bot_results.json",
    "AGENT_RESULTS": "output/agent_results.json",
}
FINAL_FIELDS = ["verdict", "exception_type", "resolution", "matched_bank_ids"]
VERDICTS = ["MATCH", "EXCEPTION"]
EXCEPTION_TYPES = list(get_args(ExceptionType))  # same vocabulary as the agent (D14)
RESOLUTIONS = list(get_args(Resolution))


def source_hash(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()[:16]


def import_results(conn, bot_path, agent_path):
    """Add bot results, agent suggestions and skill decisions (D35) as audit events.
    Re-importing adds nothing new."""
    from app.skills.audit import import_decisions

    added = import_decisions(conn)
    for r in json.loads(Path(bot_path).read_text()):
        h = source_hash(r)
        if not db.has_source(conn, r["ledger_id"], "bot_result", h):
            db.append(conn, r["ledger_id"], "bot_result", "rpa-bot",
                      {"status": r["status"], "account": r["account"], "amount": r["amount"],
                       "source_hash": h})
            added += 1
    for r in json.loads(Path(agent_path).read_text()):
        h = source_hash(r)
        if not db.has_source(conn, r["ledger_id"], "agent_suggestion", h):
            calls = r["calls"]
            payload = {k: r[k] for k in ["rpa_status", "snapshot", "answer", "amount_checks",
                                         "raw_reason", "validation_notes", "queries_used",
                                         "budget", "scratchpad"]}
            payload |= {"skill_evidence": r.get("skill_evidence", []),
                        "skill_conflicts": r.get("skill_conflicts", []),  # absent in older runs
                        "score_parts": r.get("score_parts"),  # D29 routing score parts; None before D29
                        "score_fields": r.get("score_fields"),  # D34 field comparison; None before D34
                        "score_version": r.get("score_version"),
                        "cited_rows": r.get("cited_rows")}  # D35 provenance; None before D35
            payload |= {"model": calls[0]["model"] if calls else None, "model_calls": len(calls),
                        "cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
                        "latency_s": r["latency_s"], "source_hash": h}
            db.append(conn, r["ledger_id"], "agent_suggestion", payload["model"] or "agent", payload)
            added += 1
    return added


SNAPSHOT_TABLES = ("ledger", "bank", "ledger_history")


def read_snapshot(path):
    """All rows of the snapshot the agent saw, read-only: {table: [row dicts]}."""
    if not Path(path).is_file():
        return {t: [] for t in SNAPSHOT_TABLES}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY date, id")]
                for t in SNAPSHOT_TABLES}
    finally:
        conn.close()


def correction_from_form(form, bank_ids):
    """Read and check a reviewer's correction. Returns (final dict, list of errors)."""
    final = {
        "verdict": form.get("verdict", ""),
        "exception_type": form.get("exception_type") or None,
        "resolution": form.get("resolution", ""),
        "matched_bank_ids": [s.strip() for s in form.get("matched_bank_ids", "").split(",") if s.strip()],
    }
    errors = []
    if final["verdict"] not in VERDICTS:
        errors.append("Pick a verdict.")
    if final["resolution"] not in RESOLUTIONS:
        errors.append("Pick a resolution.")
    if final["verdict"] == "MATCH" and final["exception_type"]:
        errors.append("A MATCH has no exception type.")
    if final["verdict"] == "EXCEPTION" and final["exception_type"] not in EXCEPTION_TYPES:
        errors.append("Pick an exception type for an EXCEPTION.")
    unknown = [i for i in final["matched_bank_ids"] if i not in bank_ids]
    if unknown:
        errors.append(f"Not bank rows in this case's snapshot: {', '.join(unknown)}")
    return final, errors


# The parts of Python's routing score (app/agent/score.py, D29 + D34), in display order.
SCORE_PARTS = [("field_agreement", "Field agreement", "the answer's type explains exactly the field differences "
                "Python found below (D34)"),
               ("validation", "Validation", "1 = first answer valid, 0.5 = after a retry, 0 = Python fallback"),
               ("skill_agreement", "Skill agreement", "0 if an approved skill's signal contradicts the answer"),
               ("query_coverage", "Query coverage", "queries used out of a full 8-query investigation"),
               ("sum_check", "Sum check", "Python's recomputed amounts fit the answer's type")]
# The field comparison behind field agreement (app/agent/fields.py, D34), in display order.
FIELD_LABELS = [("date_delta_days", "Date difference (days)"), ("payee", "Payee vs ledger counterparty"),
                ("bank_code", "Bank code in description vs account"), ("reference", "Reference"),
                ("currency", "Currency"), ("amount_difference", "Amount difference (bank - ledger)")]


def item_state(conn, ledger_id):
    bot = db.latest(conn, ledger_id, "bot_result")
    suggestion = db.latest(conn, ledger_id, "agent_suggestion")
    decision = db.latest(conn, ledger_id, "human_decision")
    # A decision only counts for the suggestion it was made on.
    if decision and suggestion and decision["payload"]["suggestion_event_id"] != suggestion["id"]:
        decision = None
    return {"ledger_id": ledger_id, "bot": bot, "suggestion": suggestion, "decision": decision}


def create_app(overrides=None):
    load_dotenv()
    app = Flask(__name__)
    for key, default in DEFAULTS.items():
        app.config[key] = os.environ.get(key, default)
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY") or os.urandom(16)
    app.config.update(overrides or {})
    app.jinja_env.filters["check_value"] = display_value
    app.jinja_env.filters["past"] = lambda d: {"approve": "approved", "reject": "rejected"}.get(d, d)

    def conn():
        return db.connect(app.config["REVIEW_DB"])

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            token = session.get("csrf", "")
            if not token or not hmac.compare_digest(request.form.get("csrf", ""), token):
                abort(400, "Form expired. Reload the page and try again.")

    @app.context_processor
    def csrf_token():
        session.setdefault("csrf", secrets.token_urlsafe(16))
        return {"csrf": session["csrf"]}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/review")
    def index():
        c = conn()
        ids = [r[0] for r in c.execute(
            "SELECT DISTINCT ledger_id FROM audit_log WHERE kind = 'agent_suggestion' ORDER BY ledger_id")]
        items = [item_state(c, i) for i in ids]
        pending = sum(1 for i in items if not i["decision"])
        return render_template("index.html", items=items, pending=pending)

    @app.route("/item/<ledger_id>", methods=["GET", "POST"])
    def item(ledger_id):
        c = conn()
        state = item_state(c, ledger_id)
        if not state["suggestion"]:
            abort(404)
        s = state["suggestion"]["payload"]
        snapshot = read_snapshot(s["snapshot"])
        bank_ids = {r["id"] for r in snapshot["bank"]}
        errors, form = [], {}

        if request.method == "POST":
            form = request.form
            reviewer = form.get("reviewer", "").strip()
            choice = form.get("decision")
            if not reviewer:
                errors.append("Enter your name.")
            if form.get("suggestion_event_id") != str(state["suggestion"]["id"]):
                errors.append("A newer suggestion was imported. Reload the page.")
            if choice == "approve":
                final = {k: s["answer"][k] for k in FINAL_FIELDS}
            elif choice == "reject":
                final, more = correction_from_form(form, bank_ids)
                errors += more
                if not form.get("note", "").strip():
                    errors.append("Say why you reject it.")
            else:
                errors.append("Choose approve or reject.")
            if not errors:
                session["reviewer"] = reviewer
                db.append(c, ledger_id, "human_decision", reviewer,
                          {"suggestion_event_id": state["suggestion"]["id"], "decision": choice,
                           "final": final, "note": form.get("note", "").strip()})
                return redirect(url_for("item", ledger_id=ledger_id))

        # Re-render from the raw reason so older imported suggestions get the same display rules.
        a = s["answer"] | ({"reason": render_reason(s["raw_reason"], s["amount_checks"])}
                           if s.get("raw_reason") else {})
        cited = {ledger_id, *a["evidence_row_ids"], *a["matched_bank_ids"]}
        rows = {t: [r for r in snapshot[t] if r["id"] in cited] for t in ("ledger", "bank")}
        return render_template(
            "item.html", state=state, s=s, a=a, rows=rows,
            history=db.events(c, ledger_id), errors=errors, form=form,
            reviewer=session.get("reviewer", ""), verdicts=VERDICTS,
            exception_types=EXCEPTION_TYPES, resolutions=RESOLUTIONS,
            # the cut-off of the score version this suggestion was recorded with (before D34: d29)
            threshold=config.load_routing(s.get("score_version") or "d29")["threshold"],
            score_parts=SCORE_PARTS, field_labels=FIELD_LABELS)

    @app.get("/item/<ledger_id>/records")
    def records(ledger_id):
        """Every ledger and bank row the agent could query for this item."""
        state = item_state(conn(), ledger_id)
        if not state["suggestion"]:
            abort(404)
        s = state["suggestion"]["payload"]
        a = s["answer"]
        return render_template(
            "records.html", state=state, a=a, tables=read_snapshot(s["snapshot"]),
            matched=set(a["matched_bank_ids"]), cited=set(a["evidence_row_ids"]))

    from app.demo import bp as demo_home  # the guided home page at / (app/demo)
    app.register_blueprint(demo_home)

    @app.get("/audit")
    def audit():
        return render_template("audit.html", events=db.events(conn(), request.args.get("ledger_id")))

    return app
