"""Build the demo dataset in data/demo/ from the ReconEval TRAIN split (eval stays untouched).

Run from the repo root:  python data/build_demo.py

Writes:
  data/demo/ledger.csv      company ledger rows   (bot + agent may read)
  data/demo/bank.csv        bank rows + decoys    (bot + agent may read)
  data/demo/answer_key.csv  expected answers      (evaluation only; never give to bot or agent)
"""

import csv
import random
from pathlib import Path

from datasets import load_from_disk

from adapter import BANK_COLUMNS, LEDGER_COLUMNS, to_bank_row, to_ledger_row

SEED = 42
OUT = Path("data/demo")
KEY_COLUMNS = ["ledger_id", "item_id", "source", "verdict", "exception_type",
               "severity", "resolution", "expected_bank_ids"]

# One pick per slot. Slots cover the required types; the last slot is "any other train item".
REQUIRED = ["MATCH", "MATCH", "FX_CONVERSION_ERROR", "DUPLICATE",
            "AMOUNT_MISMATCH", "VALUE_DATE_MISMATCH", "MISSING_MESSAGE"]
N_RECONEVAL = 8
N_DECOYS = 10


def type_of(item):
    return item["expected"]["exception_type"] or "MATCH"


def dates_differ(item):
    # Some VALUE_DATE_MISMATCH rows are only "late-booked" (booked_at vs value_date), and our
    # ledger has no booked_at, so they'd be undetectable. Only pick rows where the dates differ.
    return str(item["ledger"]["value_date"])[:10] != str(item["statement"]["value_date"])[:10]


def pick_reconeval(train, rng):
    picked = []
    for wanted in REQUIRED:
        pool = [i for i in train if type_of(i) == wanted and i not in picked]
        if wanted == "VALUE_DATE_MISMATCH":
            pool = [i for i in pool if dates_differ(i)]
        picked.append(rng.choice(pool))
    while len(picked) < N_RECONEVAL:
        picked.append(rng.choice([i for i in train if i not in picked]))
    return picked


# Hand-made cases ReconEval doesn't cover (DECISIONS.md D9: extra types, scored separately).
# Each: ledger rows, bank rows, and the shared answer. Amounts are strings, like ReconEval.
HANDMADE = [
    {
        "name": "FEE",
        "ledger": [("2026-03-02", "Client X", "Invoice 2041", "5000.00", "USD", "", "CHASUS33XXX")],
        "bank": [("2026-03-03", "WIRE IN CLIENT X", "4985.00", "USD", "CHASUS33XXX")],
        "answer": ("EXCEPTION", "FEE_DEDUCTION", "LOW", "auto-adjust"),
    },
    {
        "name": "SPLIT",
        "ledger": [("2026-03-05", "Beta Corp", "Invoice 2042", "10000.00", "USD", "", "CHASUS33XXX")],
        "bank": [("2026-03-06", "BETA CORP PMT 1/2", "6000.00", "USD", "CHASUS33XXX"),
                 ("2026-03-09", "BETA CORP PMT 2/2", "4000.00", "USD", "CHASUS33XXX")],
        "answer": ("EXCEPTION", "SPLIT_PAYMENT", "LOW", "flag-review"),
    },
    {
        "name": "COMBINED",
        "ledger": [("2026-03-10", "Gamma LLC", "Inv 101", "300.00", "USD", "", "CHASUS33XXX"),
                   ("2026-03-10", "Gamma LLC", "Inv 102", "700.00", "USD", "", "CHASUS33XXX")],
        "bank": [("2026-03-12", "GAMMA LLC", "1000.00", "USD", "CHASUS33XXX")],
        "answer": ("EXCEPTION", "COMBINED_PAYMENT", "LOW", "flag-review"),
    },
    {
        "name": "FX_FEE",
        # Paid EUR 2,000 at 1.0923 = USD 2,184.60 booked; bank debited USD 2,191.35.
        "ledger": [("2026-03-16", "Mueller GmbH", "EUR 2,000", "-2184.60", "USD", 1.0923, "DEUTDEFFXXX")],
        "bank": [("2026-03-17", "MUELLER GMBH FX", "-2191.35", "USD", "DEUTDEFFXXX")],
        "answer": ("EXCEPTION", "FX_FEE", "MEDIUM", "flag-review"),
    },
]


def write_csv(path, columns, rows):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main():
    rng = random.Random(SEED)
    train = list(load_from_disk("data/raw/recon-eval")["train"])
    picked = pick_reconeval(train, rng)

    # Bank ids are random 3-digit numbers so an id never reveals which ledger row it pairs with.
    bank_ids = iter(f"B-{n}" for n in rng.sample(range(100, 1000), 50))
    ledger_ids = iter(f"L-{n:03d}" for n in range(1, 100))
    ledger, bank, key = [], [], []

    for item in picked:
        led = to_ledger_row(item, next(ledger_ids))
        b = to_bank_row(item, next(bank_ids))
        ledger.append(led)
        if b:
            bank.append(b)
        exp = item["expected"]
        key.append({
            "ledger_id": led["id"],
            "item_id": f"train:{item['task_id']}",  # task_id is only unique within a split
            "source": "reconeval",
            "verdict": exp["verdict"],
            "exception_type": exp["exception_type"] or "",
            "severity": exp["severity"],
            "resolution": exp["resolution"],
            "expected_bank_ids": b["id"] if b else "",
        })

    for case in HANDMADE:
        bank_rows = [dict(zip(BANK_COLUMNS, (next(bank_ids), *row))) for row in case["bank"]]
        bank.extend(bank_rows)
        verdict, ex_type, severity, resolution = case["answer"]
        for row in case["ledger"]:
            led = dict(zip(LEDGER_COLUMNS, (next(ledger_ids), *row)))
            ledger.append(led)
            key.append({
                "ledger_id": led["id"],
                "item_id": f"handmade:{case['name']}",
                "source": "handmade",
                "verdict": verdict,
                "exception_type": ex_type,
                "severity": severity,
                "resolution": resolution,
                "expected_bank_ids": ";".join(b["id"] for b in bank_rows),
            })

    # Decoys: statement rows of other train items. Skip any whose account+amount equals a demo
    # ledger row, so a decoy never accidentally changes the old bot's result.
    taken = {(r["account"], r["amount"]) for r in ledger}
    pool = [i for i in train if i not in picked and i["statement"] is not None
            and (i["ledger"]["counterparty"], i["statement"]["amount"]) not in taken]
    for item in rng.sample(pool, N_DECOYS):
        bank.append(to_bank_row(item, next(bank_ids)))

    rng.shuffle(bank)  # bank file order must not reveal pairing either

    OUT.mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "ledger.csv", LEDGER_COLUMNS, ledger)
    write_csv(OUT / "bank.csv", BANK_COLUMNS, bank)
    write_csv(OUT / "answer_key.csv", KEY_COLUMNS, key)
    print(f"ledger rows: {len(ledger)}, bank rows: {len(bank)} (incl. {N_DECOYS} decoys), "
          f"answer key rows: {len(key)}")


if __name__ == "__main__":
    main()
