"""The demo files are consistent, and no answer-key data leaks into what the bot/agent sees."""

import csv
from pathlib import Path

DEMO = Path("data/demo")


def read(name):
    with open(DEMO / name, newline="") as f:
        return list(csv.DictReader(f))


def test_every_ledger_row_has_exactly_one_answer():
    ledger_ids = [r["id"] for r in read("ledger.csv")]
    key_ids = [k["ledger_id"] for k in read("answer_key.csv")]
    assert sorted(ledger_ids) == sorted(key_ids)


def test_expected_bank_ids_exist():
    bank_ids = {b["id"] for b in read("bank.csv")}
    for k in read("answer_key.csv"):
        for bank_id in filter(None, k["expected_bank_ids"].split(";")):
            assert bank_id in bank_ids


def test_visible_files_hold_no_answers():
    for name in ["ledger.csv", "bank.csv"]:
        text = (DEMO / name).read_text()
        for leak in ["recon-0", "handmade:", "EXCEPTION", "MATCH", "verdict"]:
            assert leak not in text, f"{leak!r} leaked into {name}"
