"""Local mock of the two web pages the quarter-close bot automates (D2: Flask + Jinja).

1. Transaction review page   /review-transactions   company ledger rows + a status to pick for each
2. "Arcadia Bank (mock)"     /login, /accounts, /accounts/<name>

Element ids and texts match what robocorp/example-quarter-close-challenge's tasks.robot uses.
Data comes from CSV files; paths can be changed with env vars (see DEFAULTS).
"""

import csv
import hmac
import json
import os
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, redirect, render_template, request, session, url_for

DEFAULTS = {
    "LEDGER_CSV": "data/demo/ledger.csv",
    "BANK_CSV": "data/demo/bank.csv",
    "RESULTS_PATH": "output/bot_results.json",
}
STATUSES = ["Verified", "Unverified"]


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def reset_state(app):
    """Restore a clean state: delete the saved bot results. Returns a message."""
    results = Path(app.config["RESULTS_PATH"])
    if results.exists():
        results.unlink()
        return f"Removed {results}"
    return f"Already clean ({results} does not exist)"


def create_app(overrides=None):
    load_dotenv()
    app = Flask(__name__)
    for key, default in DEFAULTS.items():
        app.config[key] = os.environ.get(key, default)
    app.config["BANK_USER"] = os.environ.get("BANK_USER", "")
    app.config["BANK_PASSWORD"] = os.environ.get("BANK_PASSWORD", "")
    # Signs the login cookie. Random per start unless set; never hardcoded.
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY") or os.urandom(16)
    app.config.update(overrides or {})

    def ledger():
        return read_csv(app.config["LEDGER_CSV"])

    def bank():
        return read_csv(app.config["BANK_CSV"])

    def account_names():
        return sorted({row["account"] for row in ledger() + bank()})

    @app.get("/health")
    def health():
        return {"status": "ok", "ledger_rows": len(ledger()), "bank_rows": len(bank())}

    # ---- 1. Transaction review page -------------------------------------------------

    @app.route("/review-transactions", methods=["GET", "POST"])
    def review_transactions():
        rows = list(enumerate(ledger(), start=1))  # N starts at 1: transaction1, Status1, ...
        statuses, summary = {}, None
        if request.method == "POST":
            results = []
            for n, row in rows:
                status = request.form.get(f"Status{n}", "")
                status = status if status in STATUSES else ""
                statuses[n] = status
                results.append({"n": n, "ledger_id": row["id"], "account": row["account"],
                                 "amount": row["amount"], "status": status})
            path = Path(app.config["RESULTS_PATH"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(results, indent=2))
            counts = Counter(r["status"] or "blank" for r in results)
            summary = {"total": len(results), "counts": counts, "path": str(path)}
        return render_template("review.html", rows=rows, statuses=statuses, summary=summary)

    # ---- 2. Bank app ----------------------------------------------------------------

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            user, password = app.config["BANK_USER"], app.config["BANK_PASSWORD"]
            if not user or not password:
                error = "Bank credentials are not configured. Set BANK_USER and BANK_PASSWORD in .env."
            elif (hmac.compare_digest(request.form.get("email", ""), user)
                  and hmac.compare_digest(request.form.get("password", ""), password)):
                session["user"] = user
                return redirect(url_for("accounts"))
            else:
                error = "Wrong email or password."
        return render_template("login.html", error=error)

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/accounts")
    def accounts():
        if "user" not in session:
            return redirect(url_for("login"))
        return render_template("accounts.html", names=account_names())

    @app.get("/accounts/<name>")
    def account(name):
        if "user" not in session:
            return redirect(url_for("login"))
        names = account_names()
        if name not in names:
            abort(404)
        rows = [row for row in bank() if row["account"] == name]
        return render_template("account.html", name=name, names=names, rows=rows)

    return app
