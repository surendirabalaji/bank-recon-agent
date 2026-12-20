"""Snapshot contents (D13), and no answer-key data reaches the agent."""

import csv
import json
from pathlib import Path

from app.agent.run import investigate_all
from app.agent.snapshot import LEDGER_COLUMNS, select_rows
from tests.agent_fakes import FakeProvider, answer, final, tool_call


def led(id, date, account="X", ref="R"):
    return {"id": id, "date": date, "counterparty": "A", "reference": ref, "amount": "1.00",
            "currency": "USD", "fx_rate": "", "account": account}


def bank(id, date, account="X"):
    return {"id": id, "date": date, "description": "d", "amount": "1.00", "currency": "USD",
            "account": account}


def test_window_is_same_account_and_30_days_inclusive():
    target = led("L-T", "2026-03-31")
    ledger = [target, led("L-in", "2026-03-01"), led("L-out", "2026-02-28"),
              led("L-other", "2026-03-31", account="Y"), led("L-bad", "not a date")]
    banks = [bank("B-edge", "2026-04-30"), bank("B-out", "2026-05-01"),
             bank("B-other", "2026-03-31", account="Y")]
    t = select_rows(target, ledger, banks, 30)
    assert [r["id"] for r in t["ledger"]] == ["L-T", "L-in", "L-bad"]
    assert [r["id"] for r in t["bank"]] == ["B-edge"]
    assert [r["id"] for r in t["ledger_history"]] == ["L-in", "L-out"]
    assert set(t["ledger_history"][0]) == {"id", "date", "reference"}


MARKERS = ["SECRET-TASK-777", "LEAKVERDICT", "LEAKBANK", "LEAKBOT",
           "item_id", "expected_verdict", "expected_ledger_id", "expected_status"]


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def test_forbidden_fields_never_reach_the_agent(tmp_path):
    write_csv(tmp_path / "ledger.csv", [led("L-1", "2026-03-01") | {
        "item_id": "SECRET-TASK-777", "expected_verdict": "LEAKVERDICT"}])
    write_csv(tmp_path / "bank.csv", [bank("B-1", "2026-03-02") | {"expected_ledger_id": "LEAKBANK"}])
    (tmp_path / "bot.json").write_text(json.dumps(
        [{"ledger_id": "L-1", "status": "Unverified", "expected_status": "LEAKBOT"}]))

    provider = FakeProvider([
        tool_call(1, "SELECT * FROM ledger"),
        tool_call(2, "SELECT * FROM bank"),
        tool_call(3, "SELECT * FROM ledger_history"),
        final(answer()),
    ])
    results = list(investigate_all(provider, tmp_path / "ledger.csv", tmp_path / "bank.csv",
                                   tmp_path / "bot.json", tmp_path / "snaps"))

    seen_by_model = json.dumps(provider.requests)
    snapshot_bytes = Path(results[0][0]["snapshot"]).read_bytes().decode("latin-1")
    saved = json.dumps([r for r, _ in results])
    assert "B-1" in seen_by_model  # the queries really returned data
    for marker in MARKERS:
        assert marker not in seen_by_model, f"{marker} reached the model"
        assert marker not in snapshot_bytes, f"{marker} is in the snapshot"
        assert marker not in saved, f"{marker} is in the saved results"


def test_agent_code_never_opens_the_answer_key():
    for path in Path("app/agent").glob("*.py"):
        if path.name != "report.py":  # the separate scoring step
            assert "answer_key" not in path.read_text(), path


def test_ledger_allowlist_matches_the_demo_file():
    with open("data/demo/ledger.csv", newline="") as f:
        assert next(csv.reader(f)) == LEDGER_COLUMNS
