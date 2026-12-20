"""Field features for the routing score (DECISIONS.md D34). Python only, no model calls.

Compares the ledger row with the bank row the answer matched, field by field, and says which
exception types those differences point to. The score then asks one question: does the agent's
answer explain every difference Python can see, and claim no difference Python cannot see?

A bank description looks like "CP-PAY-003049 / ATLAS FREIGHT CO / CHASUS33XXX":
reference / payee / bank code. Rows that do not split into three parts get "unknown" fields.
"""

import re
from datetime import date
from decimal import Decimal

CURRENCIES = {"USD", "EUR", "GBP", "CHF", "CAD", "AUD", "JPY", "CNY", "HKD", "SGD", "SEK", "NOK", "DKK",
              "NZD", "INR", "MXN", "BRL", "ZAR", "KRW", "TRY", "PLN"}
AMOUNT = re.compile(r"^-?\d+\.\d{2}$")      # a well-formed money amount: two decimals
CP_REF = re.compile(r"^CP-[A-Z]+-(\d+)$")   # the counterparty's own reference convention
AMOUNT_TYPES = {"AMOUNT_MISMATCH", "FX_CONVERSION_ERROR", "FEE_DEDUCTION", "FX_FEE"}
CHECKED_ELSEWHERE = {"SPLIT_PAYMENT", "COMBINED_PAYMENT"}  # several rows; sums enforced by validation (D21)


def _date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def _digits(reference):
    found = re.findall(r"\d+", reference or "")
    return found[-1] if found else None


def _compare(ledger_value, bank_value):
    """exact | similar (one is a prefix of the other, e.g. a truncated name or bank code) | different."""
    a, b = (ledger_value or "").strip().upper(), (bank_value or "").strip().upper()
    if not a or not b:
        return "unknown"
    if a == b:
        return "exact"
    return "similar" if a.startswith(b) or b.startswith(a) else "different"


def matched_row(answer, target, bank_rows):
    """The bank row the answer matched. If it cites none, the row whose reference carries the ledger
    reference's number (so a corrupted row the agent would not match is still compared); else None."""
    for b in bank_rows:
        if b["id"] in answer["matched_bank_ids"]:
            return b
    digits = _digits(target.get("reference"))
    for b in bank_rows:
        if digits and digits in re.findall(r"\d+", (b.get("description") or "").split(" / ")[0]):
            return b
    return None


def features(target, row):
    """Field-by-field comparison of the ledger row and one bank row (None = no bank row).
    A missing column reads as unknown."""
    if row is None:
        return {"row": False}
    parts = [p.strip() for p in (row.get("description") or "").split(" / ")]
    reference, payee, code = parts if len(parts) == 3 else (None, None, None)
    d_ledger, d_bank = _date(target.get("date")), _date(row.get("date"))
    readable = AMOUNT.match(row.get("amount") or "") and AMOUNT.match(target.get("amount") or "")
    cp = CP_REF.match(reference or "")
    return {
        "row": True,
        # None = a date that does not parse (corrupted); "unknown" = no date column at all
        "date_delta_days": (abs((d_bank - d_ledger).days) if d_ledger and d_bank else
                            "unknown" if not (target.get("date") and row.get("date")) else None),
        "payee": _compare(target.get("counterparty"), payee),
        "bank_code": _compare(target.get("account"), code),
        "reference": ("exact" if reference and reference == target.get("reference") else
                      "cp_convention" if cp and cp.group(1) == _digits(target.get("reference")) else
                      "other" if reference else "unknown"),
        "currency": ("invalid" if row.get("currency") not in CURRENCIES else
                     "same" if row.get("currency") == target.get("currency") else "different"),
        "amount_difference": str(Decimal(row["amount"]) - Decimal(target["amount"])) if readable else None,
    }


def pointed_types(f):
    """The exception types the field differences point to (empty set = the fields look like a MATCH)."""
    if not f["row"]:
        return {"MISSING_MESSAGE"}
    types = set()
    if f["date_delta_days"] is None or f["amount_difference"] is None or f["currency"] == "invalid":
        types.add("FIELD_CORRUPTION")
    elif f["date_delta_days"] not in ("unknown", 0):
        types.add("VALUE_DATE_MISMATCH")
    types |= {"different": {"BENEFICIARY_MISMATCH"}, "similar": {"PARTIAL_MATCH"}}.get(f["payee"], set())
    types |= {"different": {"COUNTERPARTY_MISMATCH"}, "similar": {"PARTIAL_MATCH"}}.get(f["bank_code"], set())
    if f["reference"] == "exact":
        types.add("DUPLICATE")
    if f["currency"] == "different":
        types.add("FX_CONVERSION_ERROR")
    elif f["amount_difference"] is not None and Decimal(f["amount_difference"]) != 0:
        types |= AMOUNT_TYPES - {"FX_CONVERSION_ERROR"}
    return types


def field_agreement(answer, target, bank_rows):
    """{"value", "features", "pointed"}: value 1 if the answer agrees with the field differences, else 0.

    MATCH agrees when no field differs. An exception type agrees when the fields point to it, and any
    amount type agrees with any amount or currency difference. Split/combined payments are checked elsewhere."""
    f = features(target, matched_row(answer, target, bank_rows))
    pointed = pointed_types(f)
    kind = "MATCH" if answer["verdict"] == "MATCH" else answer["exception_type"]
    if kind == "MATCH":
        ok = not pointed
    elif kind in CHECKED_ELSEWHERE:
        ok = True
    elif kind in AMOUNT_TYPES:
        ok = bool(pointed & AMOUNT_TYPES)
    else:
        ok = kind in pointed
    return {"value": 1.0 if ok else 0.0, "features": f, "pointed": sorted(pointed)}
