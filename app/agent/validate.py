"""Check an Answer against the snapshot, in Python (DECISIONS.md D14).

The model proposes; this module decides whether the cited rows really support the answer.
All money math uses Decimal on the raw CSV strings.
"""

import re
from decimal import Decimal, InvalidOperation

# Hand-typed money: 1,234 or 12.34 style figures. Rates like 1.0923 (4+ decimals) are allowed.
MONEY_PATTERN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{1,2}(?!\d)")
PLACEHOLDER = re.compile(r"\{check_(\d+)\}")


def to_decimal(text):
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def compute(check, rows):
    """Recompute one amount check. Returns (Decimal result, error message or None)."""
    values = []
    for op in check.operands:
        value = to_decimal(rows[op.row_id].get(op.field, "")) if op.row_id in rows else None
        if value is None:
            return None, f"{op.row_id}.{op.field} is not a number"
        values.append(-value if op.sign == "-" and check.operation == "signed_sum" else value)

    if check.operation == "signed_sum":
        for op in check.operands:
            if op.field == "amount" and rows[op.row_id]["currency"] != check.currency:
                return None, f"{op.row_id} is in {rows[op.row_id]['currency']}, not {check.currency}"
        return sum(values, Decimal(0)), None
    if check.operation == "multiply":
        result = Decimal(1)
        for v in values:
            result *= v
        return result, None
    if len(values) != 2 or values[1] == 0:
        return None, "divide needs exactly two operands and a non-zero divisor"
    return values[0] / values[1], None


def check_amounts(checks, rows):
    """Validate every amount check. Returns (list of validated dicts, list of errors)."""
    validated, errors = [], []
    for n, check in enumerate(checks, start=1):
        claimed = to_decimal(check.claimed_result)
        result, error = compute(check, rows)
        if claimed is None:
            error = f"claimed_result {check.claimed_result!r} is not a number"
        elif error is None:
            if check.operation != "signed_sum":  # compare at the claimed precision
                result = result.quantize(Decimal(1).scaleb(claimed.as_tuple().exponent))
            if result != claimed:
                error = f"claimed {claimed}, but the cited rows give {result}"
        if error:
            errors.append(f"check_{n}: {error}")
        else:
            validated.append({"name": f"check_{n}", "value": str(result), "currency": check.currency,
                              **check.model_dump()})
    return validated, errors


def validate(answer, snapshot_tables, seen_ids, target_id):
    """Return (validated amount checks, rendered reason, errors). No errors means accepted."""
    rows = {r["id"]: r for table in ("ledger", "bank") for r in snapshot_tables[table]}
    known = set(rows) | {r["id"] for r in snapshot_tables["ledger_history"]}
    bank_ids = {r["id"] for r in snapshot_tables["bank"]}
    seen = set(seen_ids) | {target_id}
    errors = []

    cited = set(answer.evidence_row_ids) | set(answer.matched_bank_ids)
    cited |= {op.row_id for c in answer.amount_checks for op in c.operands}
    for row_id in sorted(cited):
        if row_id not in known:
            errors.append(f"{row_id} is not in the snapshot")
        elif row_id not in seen:
            errors.append(f"{row_id} never appeared in a query result")
    for row_id in answer.matched_bank_ids:
        if row_id in known and row_id not in bank_ids:
            errors.append(f"matched id {row_id} is not a bank row")

    checks, check_errors = check_amounts(answer.amount_checks, rows)
    errors += check_errors

    if answer.matched_bank_ids:
        needed = {target_id, *answer.matched_bank_ids}
        if not any(needed <= {op.row_id for op in c.operands} for c in answer.amount_checks):
            errors.append("no amount check links the target ledger row to all matched bank rows")

    if answer.verdict == "MATCH" and answer.exception_type is not None:
        errors.append("MATCH must have exception_type null")
    if answer.verdict == "MATCH" and not answer.matched_bank_ids:
        errors.append("MATCH needs at least one matched bank row")
    if answer.verdict == "EXCEPTION" and answer.exception_type is None and answer.resolution != "escalate":
        errors.append("EXCEPTION needs an exception_type unless resolution is escalate")
    if answer.missing_evidence and answer.resolution != "escalate":
        errors.append("missing_evidence is listed, so resolution must be escalate")

    if MONEY_PATTERN.search(PLACEHOLDER.sub("", answer.reason)):
        errors.append("reason contains a typed money figure; use {check_N} placeholders")
    values = {c["name"]: f"{Decimal(c['value']):,} {c['currency']}" for c in checks}
    for name in {f"check_{n}" for n in PLACEHOLDER.findall(answer.reason)} - set(values):
        errors.append(f"reason uses {{{name}}}, which is not a valid amount check")
    reason = PLACEHOLDER.sub(lambda m: values.get(f"check_{m.group(1)}", m.group(0)), answer.reason)

    return checks, reason, errors
