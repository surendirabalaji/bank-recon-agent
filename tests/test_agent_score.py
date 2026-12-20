"""Python routing score (app/agent/score.py, D29/D34): each part, both versions, and that it ignores model confidence."""

import math

from app.agent import config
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


WEIGHTS = {"intercept": -2.0, "field_agreement": 4.0, "process": 0.1}


def test_score_parts_and_d29_average():
    s = routing_score(ans("MATCH"), retries=0, skill_conflicts=[], queries_used=2, target=TARGET, bank_rows=SAME,
                      weights=None)
    assert s["parts"] == {"validation": 1.0, "skill_agreement": 1.0, "query_coverage": 0.25, "sum_check": 1.0,
                          "field_agreement": 1.0}
    assert s["score"] == 0.8125  # d29: the average of the four process parts, field agreement not used
    s = routing_score(ans("MATCH"), 1, ["conflict"], 9, TARGET, SAME, None)
    assert s["parts"]["validation"] == 0.5 and s["parts"]["skill_agreement"] == 0.0
    assert s["parts"]["query_coverage"] == 1.0
    assert routing_score(ans(reason="validation_failed", ids=()), 1, [], 8, TARGET, SAME)["parts"]["validation"] == 0.0


def test_d34_score_is_a_logistic_of_field_agreement_and_process():
    agree = routing_score(ans("MATCH"), 0, [], 2, TARGET, SAME, WEIGHTS)
    differ = routing_score(ans("MATCH"), 0, [], 2, TARGET, LESS, WEIGHTS)  # MATCH, but the amounts differ
    assert differ["parts"]["field_agreement"] == 0.0
    assert agree["score"] == round(1 / (1 + math.exp(-(-2.0 + 4.0 + 0.1 * 0.8125))), 4)
    assert differ["score"] < 0.5 < agree["score"]


def test_fallback_config_is_the_old_score():
    assert config.load_routing("d29") == {"version": "d29", "weights": None, "threshold": 0.8438}


def test_score_does_not_read_model_confidence():
    for weights in (None, WEIGHTS):
        a = routing_score(ans("MATCH", confidence=0.01), 0, [], 4, TARGET, SAME, weights)
        b = routing_score(ans("MATCH", confidence=0.99), 0, [], 4, TARGET, SAME, weights)
        assert a == b


def test_reroute_restores_policy_and_skill_reasons_hidden_by_an_old_threshold():
    # D34: the D28 EVAL runs were recorded with a confidence threshold that wrote below_threshold over
    # the policy reason. reroute() redoes Python's routing on the saved answer, before any score cut-off.
    from app.agent.policy import load_policy
    from app.agent.validate import reroute

    policy = load_policy()
    saved = {"verdict": "EXCEPTION", "exception_type": "AMOUNT_MISMATCH", "missing_evidence": [],
             "resolution": "escalate", "proposed_resolution": "escalate", "escalation_reason": "below_threshold"}
    assert reroute(saved, policy)["escalation_reason"] == "policy"
    match = saved | {"verdict": "MATCH", "exception_type": None, "proposed_resolution": "auto-adjust"}
    assert reroute(match, policy)[("escalation_reason")] is None
    assert reroute(match, policy, ["conflict"])["escalation_reason"] == "skill_conflict"
    failed = saved | {"escalation_reason": "validation_failed"}
    assert reroute(failed, policy) == failed
