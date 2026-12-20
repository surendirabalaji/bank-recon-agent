"""Python routing score (app/agent/score.py, D29): each part, and that it ignores model confidence."""

from app.agent.score import routing_score, sum_check

TARGET = {"id": "L-1", "amount": "100.00", "currency": "USD"}
SAME = [{"id": "B-1", "amount": "100.00", "currency": "USD"}]
LESS = [{"id": "B-1", "amount": "98.00", "currency": "USD"}]
EUR = [{"id": "B-1", "amount": "100.00", "currency": "EUR"}]
BAD = [{"id": "B-1", "amount": "1OO.00", "currency": "USD"}]


def ans(verdict="EXCEPTION", t=None, ids=("B-1",), reason=None, confidence=0.99):
    return {"verdict": verdict, "exception_type": t, "matched_bank_ids": list(ids),
            "escalation_reason": reason, "confidence": confidence}


def test_sum_check_match_and_non_amount_types_need_equal_amounts_in_one_currency():
    assert sum_check(ans("MATCH"), TARGET, SAME) == 1.0
    assert sum_check(ans("MATCH"), TARGET, LESS) == 0.0
    assert sum_check(ans("MATCH"), TARGET, EUR) == 0.0
    assert sum_check(ans(t="COUNTERPARTY_MISMATCH"), TARGET, SAME) == 1.0


def test_sum_check_amount_types_need_a_difference():
    assert sum_check(ans(t="AMOUNT_MISMATCH"), TARGET, LESS) == 1.0
    assert sum_check(ans(t="AMOUNT_MISMATCH"), TARGET, SAME) == 0.0
    assert sum_check(ans(t="FX_CONVERSION_ERROR"), TARGET, EUR) == 1.0


def test_sum_check_missing_message_and_unreadable_amounts():
    assert sum_check(ans(t="MISSING_MESSAGE", ids=()), TARGET, []) == 1.0
    assert sum_check(ans(t="MISSING_MESSAGE"), TARGET, SAME) == 0.0
    assert sum_check(ans(t="FIELD_CORRUPTION"), TARGET, BAD) == 1.0
    assert sum_check(ans("MATCH"), TARGET, BAD) == 0.0
    assert sum_check(ans(ids=()), TARGET, SAME) == 0.0  # untyped fallback cites nothing


def test_score_parts_and_average():
    s = routing_score(ans("MATCH"), retries=0, skill_conflicts=[], queries_used=2, target=TARGET, bank_rows=SAME)
    assert s["parts"] == {"validation": 1.0, "skill_agreement": 1.0, "query_coverage": 0.25, "sum_check": 1.0}
    assert s["score"] == 0.8125
    s = routing_score(ans("MATCH"), 1, ["conflict"], 9, TARGET, SAME)
    assert s["parts"]["validation"] == 0.5 and s["parts"]["skill_agreement"] == 0.0
    assert s["parts"]["query_coverage"] == 1.0
    assert routing_score(ans(reason="validation_failed", ids=()), 1, [], 8, TARGET, SAME)["parts"]["validation"] == 0.0


def test_score_does_not_read_model_confidence():
    a = routing_score(ans("MATCH", confidence=0.01), 0, [], 4, TARGET, SAME)
    b = routing_score(ans("MATCH", confidence=0.99), 0, [], 4, TARGET, SAME)
    assert a == b
