"""Check an Answer against the snapshot, in Python (DECISIONS.md D14).

The model proposes; this module decides whether the cited rows really support the answer.
All money math uses Decimal on the raw CSV strings.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.agent.policy import policy_resolution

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


def total(row_ids, rows):
    """Exact sum of the rows' amounts, or (None, error) if they can't be added up."""
    currencies = {rows[i]["currency"] for i in row_ids}
    if len(currencies) != 1:
        return None, f"rows {sorted(row_ids)} are in more than one currency: {sorted(currencies)}"
    values = [to_decimal(rows[i]["amount"]) for i in row_ids]
    if None in values:
        return None, f"rows {sorted(row_ids)} include a non-numeric amount"
    return sum(values, Decimal(0)), None


def combination_errors(answer, rows, target_id):
    """SPLIT/COMBINED claims must add up exactly (D21).

    SPLIT_PAYMENT:    2+ matched bank rows sum to the target ledger amount.
    COMBINED_PAYMENT: 1 matched bank row equals the target plus the other cited ledger rows.
    """
    kind = answer.exception_type
    if kind not in ("SPLIT_PAYMENT", "COMBINED_PAYMENT"):
        return []
    bank = [i for i in answer.matched_bank_ids if i in rows]
    if kind == "SPLIT_PAYMENT":
        if len(bank) < 2:
            return ["SPLIT_PAYMENT needs at least two matched bank rows"]
        parts, whole = bank, [target_id]
    else:
        ledger = sorted({target_id} | {i for i in answer.evidence_row_ids
                                       if i in rows and i not in answer.matched_bank_ids
                                       and "description" not in rows[i]})
        if len(bank) != 1:
            return ["COMBINED_PAYMENT needs exactly one matched bank row"]
        if len(ledger) < 2:
            return ["COMBINED_PAYMENT needs the other ledger rows it combines in evidence_row_ids"]
        parts, whole = ledger, bank
    (part_sum, e1), (whole_sum, e2) = total(parts, rows), total(whole, rows)
    if e1 or e2:
        return [f"{kind}: {e1 or e2}"]
    if (part_sum, rows[parts[0]]["currency"]) != (whole_sum, rows[whole[0]]["currency"]):
        return [f"{kind}: {' + '.join(parts)} = {part_sum}, but {' + '.join(whole)} = {whole_sum}"]
    return []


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
            errors.append(f"{row_id} was never returned as a table row by your queries (an id typed "
                          "into the SQL does not count) and was not provided to you")
    for row_id in answer.matched_bank_ids:
        if row_id in known and row_id not in bank_ids:
            errors.append(f"matched id {row_id} is not a bank row")

    checks, check_errors = check_amounts(answer.amount_checks, rows)
    errors += check_errors

    if answer.matched_bank_ids:
        needed = {target_id, *answer.matched_bank_ids}
        if not any(needed <= {op.row_id for op in c.operands} for c in answer.amount_checks):
            errors.append("no amount check links the target ledger row to all matched bank rows")

    errors += combination_errors(answer, rows, target_id)

    if answer.verdict == "MATCH" and answer.exception_type is not None:
        errors.append("MATCH must have exception_type null")
    if answer.verdict == "MATCH" and not answer.matched_bank_ids:
        errors.append("MATCH needs at least one matched bank row")
    # (EXCEPTION without a type is allowed: routing escalates it as no_policy, D22.)
    if answer.exception_type == "MISSING_MESSAGE" and answer.matched_bank_ids:
        errors.append("MISSING_MESSAGE means no bank row matches; matched_bank_ids must be empty")

    if MONEY_PATTERN.search(PLACEHOLDER.sub("", answer.reason)):
        errors.append("reason contains a typed money figure; use {check_N} placeholders")
    names = {c["name"] for c in checks}
    for name in {f"check_{n}" for n in PLACEHOLDER.findall(answer.reason)} - names:
        errors.append(f"reason uses {{{name}}}, which is not a valid amount check")

    return checks, render_reason(answer.reason, checks), errors


def is_rate(check):
    """A rate: amount divided by amount (e.g. GBP/USD), or a currency label like 'GBP/USD'."""
    ops = check["operands"]
    return ((check["operation"] == "divide" and all(o["field"] == "amount" for o in ops))
            or "/" in check["currency"])


def display_value(check):
    """How a validated value is shown to people. Rates: 4 decimals. Money: as validated.

    Only the display is rounded; the stored, validated value stays exact.
    """
    value = Decimal(check["value"])
    if is_rate(check):
        value = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return f"{value:,} {check['currency']}"


def render_reason(raw_reason, checks):
    """Fill {check_N} placeholders with the display form of the validated values."""
    values = {c["name"]: display_value(c) for c in checks}
    return PLACEHOLDER.sub(lambda m: values.get(f"check_{m.group(1)}", m.group(0)), raw_reason)


def route(public, policy, skill_conflicts=()):
    """Set the resolution and decide escalation in Python (D20, D22, D26).

    proposed_resolution comes from the policy table. Escalate when the table has no entry, when
    evidence needed to prove a link is missing, when the answer contradicts an approved skill's
    signal (a person decides which is right), or when the policy itself says escalate (e.g.
    AMOUNT_MISMATCH). The score threshold (D29) is applied afterwards, in Investigation.run().
    For MISSING_MESSAGE the absent bank row *is* the finding, so missing evidence never blocks it.
    """
    proposed = policy_resolution(policy, public["verdict"], public["exception_type"])
    blocking = (public["exception_type"] != "MISSING_MESSAGE"
                and any(m["blocking"] for m in public["missing_evidence"]))
    if proposed is None:
        reason = "no_policy"
    elif blocking:
        reason = "blocking_evidence"
    elif skill_conflicts:
        reason = "skill_conflict"
    elif proposed == "escalate":
        reason = "policy"
    else:
        reason = None
    return public | {"resolution": "escalate" if reason else proposed,
                     "proposed_resolution": proposed, "escalation_reason": reason}


def reroute(answer, policy, skill_conflicts=()):
    """route() redone on a saved answer, before any score threshold (D34). Saved runs may carry an old
    threshold's below_threshold in place of policy / skill-conflict reasons; this restores them.
    A Python fallback answer (validation_failed) stays as it is."""
    if answer["escalation_reason"] == "validation_failed":
        return answer
    return route(answer, policy, skill_conflicts)
