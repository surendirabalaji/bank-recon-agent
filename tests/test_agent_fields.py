"""Field features for the D33 routing score (app/agent/fields.py). Synthetic rows in the dataset's format."""

from app.agent.fields import features, field_agreement, matched_row, pointed_types

LEDGER = {"id": "L-1", "date": "2026-03-02", "counterparty": "ACME CORPORATION", "reference": "OUR-PAY-000123",
          "amount": "1000.00", "currency": "USD", "fx_rate": "", "account": "CHASUS33XXX"}
CLEAN = {"id": "B-1", "date": "2026-03-02", "description": "CP-REF-000123 / ACME CORPORATION / CHASUS33XXX",
         "amount": "1000.00", "currency": "USD", "account": "CHASUS33XXX"}


def bank(**changes):
    return CLEAN | changes


def ans(verdict="EXCEPTION", t=None, ids=("B-1",)):
    return {"verdict": verdict, "exception_type": t, "matched_bank_ids": list(ids)}


def test_clean_row_points_to_nothing_and_agrees_with_match():
    f = features(LEDGER, CLEAN)
    assert f == {"row": True, "date_delta_days": 0, "payee": "exact", "bank_code": "exact",
                 "reference": "cp_convention", "currency": "same", "amount_difference": "0.00"}
    assert pointed_types(f) == set()
    assert field_agreement(ans("MATCH"), LEDGER, [CLEAN])["value"] == 1.0
    assert field_agreement(ans(t="DUPLICATE"), LEDGER, [CLEAN])["value"] == 0.0  # claims what Python cannot see


def test_each_field_difference_points_to_its_type():
    cases = [
        (bank(date="2026-03-05"), {"VALUE_DATE_MISMATCH"}),
        (bank(description="CP-REF-000123 / MERIDIAN TRADING INC / CHASUS33XXX"), {"BENEFICIARY_MISMATCH"}),
        (bank(description="CP-REF-000123 / ACME CORP / CHASUS33XXX"), {"PARTIAL_MATCH"}),
        (bank(description="CP-REF-000123 / ACME CORPORATION / CHASUS33"), {"PARTIAL_MATCH"}),
        (bank(description="CP-REF-000123 / ACME CORPORATION / HSBCGB2LXXX"), {"COUNTERPARTY_MISMATCH"}),
        (bank(description="OUR-PAY-000123 / ACME CORPORATION / CHASUS33XXX"), {"DUPLICATE"}),
        (bank(date="2026-13-01"), {"FIELD_CORRUPTION"}),
        (bank(amount="1000.000"), {"FIELD_CORRUPTION"}),
        (bank(currency="ZZZ"), {"FIELD_CORRUPTION"}),
        (bank(currency="EUR", amount="920.00"), {"FX_CONVERSION_ERROR"}),
        (bank(amount="985.00"), {"AMOUNT_MISMATCH", "FEE_DEDUCTION", "FX_FEE"}),
    ]
    for row, expected in cases:
        assert pointed_types(features(LEDGER, row)) == expected, row


def test_counterparty_called_match_disagrees():
    # D32 blind spot: the bank code in the description differs from the account, the agent says MATCH.
    row = bank(description="CP-REF-000123 / ACME CORPORATION / GOLDENGATE-501")
    assert field_agreement(ans("MATCH"), LEDGER, [row])["value"] == 0.0
    assert field_agreement(ans(t="COUNTERPARTY_MISMATCH"), LEDGER, [row])["value"] == 1.0


def test_amount_types_agree_with_any_amount_or_currency_difference():
    assert field_agreement(ans(t="FEE_DEDUCTION"), LEDGER, [bank(amount="985.00")])["value"] == 1.0
    assert field_agreement(ans(t="AMOUNT_MISMATCH"), LEDGER, [bank(currency="EUR", amount="920.00")])["value"] == 1.0
    assert field_agreement(ans(t="AMOUNT_MISMATCH"), LEDGER, [CLEAN])["value"] == 0.0


def test_no_cited_row_falls_back_to_the_row_with_the_reference_number():
    corrupted = bank(currency="ZZZ")
    other = bank(id="B-9", description="CP-REF-999999 / SOMEONE / CHASUS33XXX")
    assert matched_row(ans(t="FIELD_CORRUPTION", ids=()), LEDGER, [other, corrupted])["id"] == "B-1"
    assert field_agreement(ans(t="FIELD_CORRUPTION", ids=()), LEDGER, [other, corrupted])["value"] == 1.0
    # nothing carries the reference: only MISSING_MESSAGE agrees
    assert field_agreement(ans(t="MISSING_MESSAGE", ids=()), LEDGER, [other])["value"] == 1.0
    assert field_agreement(ans("MATCH", ids=()), LEDGER, [other])["value"] == 0.0


def test_free_text_description_leaves_payee_code_and_reference_unknown():
    f = features(LEDGER, bank(description="WIRE IN ACME"))
    assert (f["payee"], f["bank_code"], f["reference"]) == ("unknown", "unknown", "unknown")
    assert pointed_types(f) == set()
