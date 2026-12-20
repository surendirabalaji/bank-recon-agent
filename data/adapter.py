"""Convert one ReconEval pair into our ledger row and bank row.

Mapping (DECISIONS.md D7):
  ledger counterparty = beneficiary name (who we paid)
  account             = ledger's bank code (5 accounts); the bank row goes in the same account
  bank description    = "<statement ref> / <beneficiary> / <statement bank code>"

Values are copied as-is (strings, no cleaning), so FIELD_CORRUPTION stays visible.
The ReconEval task_id and `expected` answer are NOT copied here; they go to the answer key only.
"""

LEDGER_COLUMNS = ["id", "date", "counterparty", "reference", "amount", "currency", "fx_rate", "account"]
BANK_COLUMNS = ["id", "date", "description", "amount", "currency", "account"]


def to_ledger_row(item, ledger_id):
    led = item["ledger"]
    return {
        "id": ledger_id,
        "date": str(led["value_date"])[:10],  # timestamp -> YYYY-MM-DD
        "counterparty": led["beneficiary"],
        "reference": led["ref"],
        "amount": led["amount"],
        "currency": led["ccy"],
        "fx_rate": "" if led["fx_rate"] is None else led["fx_rate"],
        "account": led["counterparty"],
    }


def to_bank_row(item, bank_id):
    """Return the bank row, or None when the statement is missing (MISSING_MESSAGE)."""
    st = item["statement"]
    if st is None:
        return None
    return {
        "id": bank_id,
        "date": str(st["value_date"])[:10],
        "description": f"{st['ref']} / {st['beneficiary']} / {st['counterparty']}",
        "amount": st["amount"],
        "currency": st["ccy"],
        "account": item["ledger"]["counterparty"],  # same account as its ledger row (D7)
    }
