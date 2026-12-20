"""Stage D scoring (app/stage_d/metrics.py): R_w rule, weighting, calibration, intervals."""

import random

from app.stage_d.metrics import (bootstrap, calibrate, caught, estimates, paired_difference,
                                 population_weights, score_row, stratified_resample)

# ReconEval r_w weights (data/raw/recon-eval-weights.json; data/raw is git-ignored) and EVAL type counts
W = {"AMOUNT_MISMATCH": 1.0, "FX_CONVERSION_ERROR": 1.0, "BENEFICIARY_MISMATCH": 0.9,
     "COUNTERPARTY_MISMATCH": 0.9, "VALUE_DATE_MISMATCH": 0.6, "MISSING_MESSAGE": 0.6,
     "PARTIAL_MATCH": 0.5, "DUPLICATE": 0.2, "FIELD_CORRUPTION": 0.2, "MATCH": 0.0}
EVAL_COUNTS = {"MATCH": 419, "AMOUNT_MISMATCH": 73, "FX_CONVERSION_ERROR": 32, "BENEFICIARY_MISMATCH": 42,
               "COUNTERPARTY_MISMATCH": 37, "VALUE_DATE_MISMATCH": 52, "MISSING_MESSAGE": 45,
               "PARTIAL_MATCH": 32, "DUPLICATE": 31, "FIELD_CORRUPTION": 37}


def exp(t):
    return {"verdict": "MATCH" if t == "MATCH" else "EXCEPTION", "exception_type": None if t == "MATCH" else t,
            "resolution": "auto-adjust"}


def ans(verdict, t=None, reason=None):
    return {"verdict": verdict, "exception_type": t, "resolution": "auto-adjust",
            "proposed_resolution": "auto-adjust", "escalation_reason": reason}


def test_caught_rule_high_weight_needs_any_flag_low_weight_needs_exact_type():
    assert caught("AMOUNT_MISMATCH", ans("EXCEPTION", "DUPLICATE"), W)
    assert caught("AMOUNT_MISMATCH", ans("EXCEPTION"), W)
    assert not caught("AMOUNT_MISMATCH", ans("MATCH"), W)
    assert not caught("DUPLICATE", ans("EXCEPTION", "FIELD_CORRUPTION"), W)
    assert caught("DUPLICATE", ans("EXCEPTION", "DUPLICATE"), W)


def test_always_exception_on_all_eval_reproduces_the_published_0_667():
    rows = [score_row(exp(t), ans("EXCEPTION"), W) for t, n in EVAL_COUNTS.items() for _ in range(n)]
    assert round(estimates(rows, {t: 1.0 for t in EVAL_COUNTS})["r_w"], 3) == 0.667


def test_weighting_a_stratified_sample_gives_the_population_value():
    # 15 per type, every MATCH called EXCEPTION, every exception right -> accuracy = 381/800
    rows = [score_row(exp(t), ans("EXCEPTION", t) if t != "MATCH" else ans("EXCEPTION", "DUPLICATE"), W)
            for t in EVAL_COUNTS for _ in range(15)]
    pop = population_weights({t: 15 for t in EVAL_COUNTS}, EVAL_COUNTS)
    assert abs(estimates(rows, pop)["verdict_accuracy"] - 381 / 800) < 1e-9


def test_policy_escalation_is_not_an_uncertain_escalation():
    policy = score_row(exp("AMOUNT_MISMATCH"),
                       ans("EXCEPTION", "AMOUNT_MISMATCH", "policy") | {"resolution": "escalate"}, W)
    doubt = score_row(exp("AMOUNT_MISMATCH"), ans("EXCEPTION", "AMOUNT_MISMATCH", "below_threshold"), W)
    assert policy["escalated"] and not policy["escalated_uncertain"]
    assert doubt["escalated_uncertain"]


def test_calibrate_picks_the_lowest_threshold_that_reaches_the_target():
    points = [(0.5, False, 1), (0.6, False, 1), (0.8, True, 1), (0.9, True, 1), (0.95, True, 1), (0.99, True, 1)]
    assert calibrate(points, 0.95)["threshold"] == 0.8
    assert calibrate(points, 0.6)["threshold"] == 0.5  # 4/6 correct already >= 0.6
    assert calibrate([(0.9, False, 1), (0.99, False, 1)], 0.9) is None


def test_calibrate_uses_population_weights():
    # one wrong answer that stands for many population cases blocks the low threshold
    points = [(0.5, False, 10), (0.8, True, 1), (0.9, True, 1)]
    assert calibrate(points, 0.9)["threshold"] == 0.8
    assert calibrate([(0.5, False, 1), (0.8, True, 30)], 0.95)["threshold"] == 0.5


def test_bootstrap_resamples_within_strata_and_is_reproducible():
    units = [{"stratum": "A", "x": 1}] * 3 + [{"stratum": "B", "x": 0}] * 2
    s = stratified_resample(units, random.Random(1))
    assert sorted(u["stratum"] for u in s) == ["A", "A", "A", "B", "B"]

    def mean_x(us):
        return sum(u["x"] for u in us) / len(us)
    assert bootstrap(units, mean_x, reps=50) == bootstrap(units, mean_x, reps=50) == (0.6, 0.6)


def test_paired_difference_of_identical_runs_is_zero():
    rows = [score_row(exp(t), ans("EXCEPTION", t), W) for t in ("MATCH", "DUPLICATE") for _ in range(3)]
    pairs = [{"stratum": r["stratum"], "a": r, "b": r} for r in rows]
    d = paired_difference(pairs, {"MATCH": 1.0, "DUPLICATE": 1.0}, "type_accuracy", reps=50)
    assert d["value"] == 0 and d["ci"] == (0, 0)
