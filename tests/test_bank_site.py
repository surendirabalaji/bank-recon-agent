"""Tests for the mock bank site: login, search count text, and submit -> bot_results.json."""

import csv
import io
import json
import threading

import pytest
import robot
from werkzeug.serving import make_server

from app.bank import create_app, reset_state

# Test-only credentials for a throwaway app instance; not real secrets.
USER, PASSWORD = "tester@example.com", "test-password"

LEDGER = [
    {"id": "L-1", "date": "2026-01-01", "counterparty": "A", "reference": "R1",
     "amount": "250.50", "currency": "USD", "fx_rate": "", "account": "ACC-1"},
    {"id": "L-2", "date": "2026-01-02", "counterparty": "B", "reference": "R2",
     "amount": "100.00", "currency": "USD", "fx_rate": "", "account": "ACC-1"},
]
BANK = [
    {"id": "B-1", "date": "2026-01-01", "description": "PAY A", "amount": "250.50", "currency": "USD", "account": "ACC-1"},
    {"id": "B-2", "date": "2026-01-02", "description": "PAY B", "amount": "100.00", "currency": "USD", "account": "ACC-1"},
    {"id": "B-3", "date": "2026-01-03", "description": "PAY C", "amount": "1100.00", "currency": "USD", "account": "ACC-1"},
]


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def app(tmp_path):
    write_csv(tmp_path / "ledger.csv", LEDGER)
    write_csv(tmp_path / "bank.csv", BANK)
    return create_app({
        "TESTING": True,
        "LEDGER_CSV": str(tmp_path / "ledger.csv"),
        "BANK_CSV": str(tmp_path / "bank.csv"),
        "RESULTS_PATH": str(tmp_path / "output" / "bot_results.json"),
        "BANK_USER": USER,
        "BANK_PASSWORD": PASSWORD,
    })


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, password=PASSWORD):
    return client.post("/login", data={"email": USER, "password": password})


def test_health(client):
    assert client.get("/health").get_json() == {"status": "ok", "ledger_rows": 2, "bank_rows": 3}


# ---- login ---------------------------------------------------------------------

def test_login_page_has_bot_selectors(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'id="inputEmail"' in html and 'id="inputPassword"' in html and ">Login</a>" in html


def test_login_success_redirects_to_accounts(client):
    response = login(client)
    assert response.status_code == 302 and response.location.endswith("/accounts")
    assert ">ACC-1</a>" in client.get("/accounts").get_data(as_text=True)


def test_login_wrong_password_rejected(client):
    assert "Wrong email or password" in login(client, "nope").get_data(as_text=True)
    assert client.get("/accounts").status_code == 302  # still logged out


def test_login_refused_when_credentials_not_configured(app):
    app.config.update(BANK_USER="", BANK_PASSWORD="")
    html = app.test_client().post("/login", data={"email": "", "password": ""}).get_data(as_text=True)
    assert "not configured" in html


def test_account_page_requires_login(client):
    assert client.get("/accounts/ACC-1").status_code == 302


# ---- search count text ---------------------------------------------------------

def test_account_page_initial_count_text(client):
    login(client)
    html = client.get("/accounts/ACC-1").get_data(as_text=True)
    assert 'id="transactions"' in html and 'class="dataTable-input"' in html
    assert "Showing 1 to 3 of 3 entries" in html


def test_search_count_text_in_real_browser(app, tmp_path):
    """Client-side filtering needs a browser: drive it with Robot Framework Browser, like the bot."""
    server = make_server("127.0.0.1", 0, app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log = io.StringIO()
    try:
        rc = robot.run(
            "tests/robot/search_count.robot",
            variable=[f"URL:http://127.0.0.1:{server.server_port}", f"USER:{USER}", f"PASSWORD:{PASSWORD}"],
            outputdir=str(tmp_path), log=None, report=None, stdout=log, stderr=log,
        )
    finally:
        server.shutdown()
    assert rc == 0, log.getvalue()


# ---- submit --------------------------------------------------------------------

def test_review_page_has_bot_selectors(client):
    html = client.get("/review-transactions").get_data(as_text=True)
    for needle in ['id="transaction1"', 'id="PaymentAccount1"', 'value="ACC-1"', 'id="PaymentAmount2"',
                   'value="100.00"', 'id="Status2"', 'class="btn-peters"', 'id="submitbutton"']:
        assert needle in html


def test_submit_writes_bot_results(app, client):
    html = client.post("/review-transactions",
                       data={"Status1": "Verified", "Status2": "Unverified"}).get_data(as_text=True)
    results = json.loads(open(app.config["RESULTS_PATH"]).read())
    assert results == [
        {"n": 1, "ledger_id": "L-1", "account": "ACC-1", "amount": "250.50", "status": "Verified"},
        {"n": 2, "ledger_id": "L-2", "account": "ACC-1", "amount": "100.00", "status": "Unverified"},
    ]
    assert 'id="myModal"' in html and "1 Verified" in html and "1 Unverified" in html


def test_submit_ignores_unknown_status(app, client):
    client.post("/review-transactions", data={"Status1": "Hacked"})
    results = json.loads(open(app.config["RESULTS_PATH"]).read())
    assert [r["status"] for r in results] == ["", ""]


def test_reset_removes_results(app, client):
    client.post("/review-transactions", data={"Status1": "Verified"})
    assert "Removed" in reset_state(app)
    assert "Already clean" in reset_state(app)
