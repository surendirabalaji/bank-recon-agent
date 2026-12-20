"""Apply the old bot's rule in plain code and compare it to the answer key.

Rule (from robocorp/example-quarter-close-challenge): in the ledger row's account, if exactly
one bank row has the exact same amount -> Verified, otherwise -> Unverified.

Run from the repo root:  python data/check_rule.py
"""

import csv
from decimal import Decimal, InvalidOperation

DEMO = "data/demo"


def read(name):
    with open(f"{DEMO}/{name}", newline="") as f:
        return list(csv.DictReader(f))


def to_amount(text):
    """Parse an amount string; a malformed one (FIELD_CORRUPTION) never matches anything."""
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def rule_status(ledger_row, bank):
    amount = to_amount(ledger_row["amount"])
    hits = [b for b in bank
            if b["account"] == ledger_row["account"]
            and amount is not None and to_amount(b["amount"]) == amount]
    return "Verified" if len(hits) == 1 else "Unverified"


def main():
    ledger, bank = read("ledger.csv"), read("bank.csv")
    key = {k["ledger_id"]: k for k in read("answer_key.csv")}

    print(f"{'ledger':7} {'rule':11} {'expected':10} {'type':20} {'source':10} note")
    wrong = []
    for row in ledger:
        status = rule_status(row, bank)
        k = key[row["id"]]
        note = ""
        if status == "Verified" and k["verdict"] == "EXCEPTION":
            note = "<-- CONFIDENTLY WRONG"
            wrong.append(row["id"])
        elif status == "Unverified" and k["verdict"] == "MATCH":
            note = "(missed match: agent should clear it)"
        print(f"{row['id']:7} {status:11} {k['verdict']:10} {k['exception_type'] or '-':20} "
              f"{k['source']:10} {note}")

    print(f"\nConfidently wrong (rule says Verified, answer is EXCEPTION): {wrong or 'none'}")


if __name__ == "__main__":
    main()
