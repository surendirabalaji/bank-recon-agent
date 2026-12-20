"""Python-computed routing score (DECISIONS.md D29, redesigned in D33). Replaces the model's
self-reported confidence for escalation; the model's confidence is still recorded and shown, but no
longer routes anything.

Five parts, each 0..1:
  validation      1 = first answer passed validation, 0.5 = passed after the retry, 0 = Python fallback
  skill_agreement 1 = no approved-skill signal contradicts the answer, 0 = a contradiction (D26)
  query_coverage  queries used / a full investigation's budget (8). A 2-query short check scores 0.25.
  sum_check       Python recomputes ledger amount vs the matched bank rows and asks whether that
                  agrees with the answer: MATCH and non-amount types need equal amounts in one
                  currency; AMOUNT_MISMATCH / FX / fee types need a difference; MISSING_MESSAGE
                  needs no matched rows. 1 = agrees, 0 = does not.
  field_agreement (D33) Python compares date, payee, bank code, reference, currency and amount of the
                  matched bank row with the ledger row (app/agent/fields.py); 1 = the answer's type
                  explains exactly the differences found, 0 = it does not.

Two versions (config.ROUTING_SCORE):
  d29  the average of the first four parts (the old score; kept as a fallback)
  d33  1 / (1 + exp(-(b0 + b1 * field_agreement + b2 * process))), process = the d29 average.
       Three numbers b0, b1, b2, fitted on the 100 saved TRAIN runs (python -m app.stage_d routing),
       so the score reads as an estimated chance that the answer is right.
Everything it reads is already recorded per item, so it can be recomputed on saved runs.
"""

import math
from decimal import Decimal, InvalidOperation

from app.agent import config
from app.agent.fields import field_agreement

FULL_BUDGET = 8  # config.BUDGET["Unverified"]
NEEDS_DIFFERENCE = {"AMOUNT_MISMATCH", "FX_CONVERSION_ERROR", "FEE_DEDUCTION", "FX_FEE"}
CHECKED_ELSEWHERE = {"SPLIT_PAYMENT", "COMBINED_PAYMENT"}  # exact sums enforced by validation (D21)
PROCESS_PARTS = ("validation", "skill_agreement", "query_coverage", "sum_check")


def _amount(text):
    try:
        return Decimal(str(text))
    except InvalidOperation:
        return None


def sum_check(answer, target, bank_rows):
    kind = "MATCH" if answer["verdict"] == "MATCH" else answer["exception_type"]
    matched = [b for b in bank_rows if b["id"] in answer["matched_bank_ids"]]
    if kind == "MISSING_MESSAGE":
        return 1.0 if not matched else 0.0
    if kind in CHECKED_ELSEWHERE:
        return 1.0
    if not matched or kind is None:
        return 0.0
    amounts = [_amount(target["amount"])] + [_amount(b["amount"]) for b in matched]
    if None in amounts:  # an unreadable amount is only explained by a corrupted field
        return 1.0 if kind == "FIELD_CORRUPTION" else 0.0
    same = amounts[0] == sum(amounts[1:]) and all(b["currency"] == target["currency"] for b in matched)
    return 1.0 if same != (kind in NEEDS_DIFFERENCE) else 0.0


def combine(parts, weights):
    """The score from the parts. weights None = d29 (plain average of the four process parts)."""
    process = sum(parts[p] for p in PROCESS_PARTS) / len(PROCESS_PARTS)
    if weights is None:
        return round(process, 4)
    z = weights["intercept"] + weights["field_agreement"] * parts["field_agreement"] + weights["process"] * process
    return round(1 / (1 + math.exp(-z)), 4)


def routing_score(answer, retries, skill_conflicts, queries_used, target, bank_rows,
                  weights=config.ROUTING["weights"]):
    """{"score", "parts", "fields"}: the number Python routes on (threshold in config.ESCALATION_THRESHOLD)."""
    fields = field_agreement(answer, target, bank_rows)
    parts = {
        "validation": 0.0 if answer["escalation_reason"] == "validation_failed" else (0.5 if retries else 1.0),
        "skill_agreement": 0.0 if skill_conflicts else 1.0,
        "query_coverage": min(1.0, queries_used / FULL_BUDGET),
        "sum_check": sum_check(answer, target, bank_rows),
        "field_agreement": fields["value"],
    }
    return {"score": combine(parts, weights), "parts": parts,
            "fields": {"features": fields["features"], "pointed": fields["pointed"]}}
