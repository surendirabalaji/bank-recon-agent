"""SPLIT/COMBINED claims must add up exactly in Python, or the answer is rejected (D21)."""

from app.agent.schema import Answer
from app.agent.validate import validate


def led(id, amount, currency="USD"):
    return {"id": id, "date": "2026-03-05", "counterparty": "C", "reference": "R", "amount": amount,
            "currency": currency, "fx_rate": "", "account": "X"}


def bank(id, amount, currency="USD"):
    return {"id": id, "date": "2026-03-06", "description": "d", "amount": amount,
            "currency": currency, "account": "X"}


TABLES = {
    "ledger": [led("L-10", "10000.00"), led("L-11", "300.00"), led("L-12", "700.00"),
               led("L-7", "144638.53")],
    "bank": [bank("B-1", "6000.00"), bank("B-2", "4000.00"), bank("B-3", "1000.00"),
             bank("B-4", "3999.00"), bank("B-716", "752731.72"), bank("B-eur", "4000.00", "EUR")],
    "ledger_history": [],
}
SEEN = {r["id"] for t in TABLES.values() for r in t}


def combination_errors_for(target, exception_type, matched, evidence):
    """Validate an answer and keep only the SPLIT/COMBINED errors (other rules are tested elsewhere)."""
    answer = Answer(verdict="EXCEPTION", exception_type=exception_type,
                    matched_bank_ids=matched, confidence=0.9, reason="r", evidence_row_ids=evidence,
                    missing_evidence=[], amount_checks=[])
    _, _, errors = validate(answer, TABLES, SEEN, target)
    return [e for e in errors if e.startswith(("SPLIT", "COMBINED"))]


def test_split_that_adds_up_is_accepted():
    assert combination_errors_for("L-10", "SPLIT_PAYMENT", ["B-1", "B-2"], ["L-10", "B-1", "B-2"]) == []


def test_split_that_does_not_add_up_is_rejected():
    errs = combination_errors_for("L-10", "SPLIT_PAYMENT", ["B-1", "B-4"], ["L-10", "B-1", "B-4"])
    assert errs == ["SPLIT_PAYMENT: B-1 + B-4 = 9999.00, but L-10 = 10000.00"]


def test_split_needs_two_bank_rows():
    errs = combination_errors_for("L-10", "SPLIT_PAYMENT", ["B-1"], ["L-10", "B-1"])
    assert errs == ["SPLIT_PAYMENT needs at least two matched bank rows"]


def test_split_with_mixed_currencies_is_rejected():
    errs = combination_errors_for("L-10", "SPLIT_PAYMENT", ["B-1", "B-eur"], ["L-10", "B-1", "B-eur"])
    assert "more than one currency" in errs[0]


def test_combined_that_adds_up_is_accepted():
    assert combination_errors_for("L-11", "COMBINED_PAYMENT", ["B-3"], ["L-11", "L-12", "B-3"]) == []


def test_combined_must_cite_the_other_ledger_rows():
    errs = combination_errors_for("L-11", "COMBINED_PAYMENT", ["B-3"], ["L-11", "B-3"])
    assert errs == ["COMBINED_PAYMENT needs the other ledger rows it combines in evidence_row_ids"]


def test_l007_style_claim_without_a_matching_sum_is_rejected():
    # The Stage A v2 answer: COMBINED_PAYMENT, no matched rows, only B-716 cited.
    errs = combination_errors_for("L-7", "COMBINED_PAYMENT", [], ["L-7", "B-716"])
    assert errs == ["COMBINED_PAYMENT needs exactly one matched bank row"]
    # Even with B-716 matched and another ledger row cited, the sum does not match.
    errs = combination_errors_for("L-7", "COMBINED_PAYMENT", ["B-716"], ["L-7", "L-10", "B-716"])
    assert errs == ["COMBINED_PAYMENT: L-10 + L-7 = 154638.53, but B-716 = 752731.72"]
