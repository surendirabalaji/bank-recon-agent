"""Turn ReconEval TRAIN items into investigator cases (same files and snapshot as the demo).

Each case is one ledger row and its statement row (none for MISSING_MESSAGE), written as
ledger.csv / bank.csv / bot.json. The bot status comes from the RPA rule in Python. The expected
answer is kept apart, for the simulated reviewer and the skill tests only.
"""

import csv
import json
import random
from decimal import Decimal, InvalidOperation
from pathlib import Path

from data.adapter import BANK_COLUMNS, LEDGER_COLUMNS, to_bank_row, to_ledger_row

DEMO_KEY = "data/demo/answer_key.csv"


def load_train():
    from datasets import load_from_disk

    return load_from_disk("data/raw/recon-eval")["train"]


def type_of(item):
    return item["expected"]["exception_type"] or "MATCH"


def demo_task_ids():
    """TRAIN items already used in the demo; never used for skills (D16)."""
    with open(DEMO_KEY, newline="") as f:
        return {r["item_id"].split(":", 1)[1] for r in csv.DictReader(f) if r["source"] == "reconeval"}


def sample(items, counts, seed, exclude):
    """Pick counts[type] items per type, reproducibly, skipping excluded task ids."""
    rng = random.Random(seed)
    by_type = {}
    for item in items:
        if item["task_id"] not in exclude:
            by_type.setdefault(type_of(item), []).append(item)
    picked = []
    for t, n in counts.items():
        pool = sorted(by_type.get(t, []), key=lambda i: i["task_id"])
        picked += rng.sample(pool, min(n, len(pool)))
    return picked


def rpa_status(ledger_row, bank_rows):
    """The bot's rule: exactly one same-account bank row with the same amount -> Verified."""
    def amount(text):
        try:
            return Decimal(text)
        except InvalidOperation:
            return None
    target = amount(ledger_row["amount"])
    hits = [b for b in bank_rows if b["account"] == ledger_row["account"]
            and target is not None and amount(b["amount"]) == target]
    return "Verified" if len(hits) == 1 else "Unverified"


def write_csv(path, columns, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def write_case(item, folder):
    """Write one case. Returns {"task_id", "dir", "expected"}; expected is never written there."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ledger = to_ledger_row(item, "L-1")
    bank = [b for b in [to_bank_row(item, "B-1")] if b]
    write_csv(folder / "ledger.csv", LEDGER_COLUMNS, [ledger])
    write_csv(folder / "bank.csv", BANK_COLUMNS, bank)
    (folder / "bot.json").write_text(json.dumps(
        [{"ledger_id": "L-1", "account": ledger["account"], "amount": ledger["amount"],
          "status": rpa_status(ledger, bank)}]))
    e = item["expected"]
    return {"task_id": item["task_id"], "dir": str(folder),
            "expected": {"verdict": e["verdict"], "exception_type": e["exception_type"]}}
