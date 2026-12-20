"""Simulated reviewer (D16): its answers come from the TRAIN answer key, not from a person.

It marks each investigator answer right or wrong on verdict + exception type and records the
correct label. These records are what the skill writer learns from.
"""

import csv


def read_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def review(case, result):
    """One correction (wrong) or confirmation (right) record."""
    a, e = result["answer"], case["expected"]
    right = a["verdict"] == e["verdict"] and a["exception_type"] == e["exception_type"]
    return {
        "task_id": case["task_id"],
        "status": "right" if right else "wrong",
        "ledger": read_rows(f"{case['dir']}/ledger.csv")[0],
        "bank": read_rows(f"{case['dir']}/bank.csv"),
        "predicted": {"verdict": a["verdict"], "exception_type": a["exception_type"],
                      "reason": a["reason"]},
        "correct": e,
        "reviewer": "simulated (TRAIN answer key)",
    }
