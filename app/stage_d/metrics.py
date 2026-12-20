"""Stage D scoring (DECISIONS.md D28). Pure functions: no files, no model calls.

Every metric is a weighted ratio  sum(w * num) / sum(w * den)  over scored rows, where w is the
row's population weight: (EVAL count of its type) / (sample count of its type). That turns a
stratified sample (equal count per type) back into an estimate for the EVAL type mix, so agent
numbers are comparable with the rules-only bot scored on all 800 EVAL cases (where w = 1).
"""

import random

# The routing reasons that mean "not sure, ask a human". "policy" is a business resolution
# (e.g. AMOUNT_MISMATCH always escalates in the D22 table), not doubt, so it is not counted here.
UNCERTAIN = {"validation_failed", "no_policy", "blocking_evidence", "skill_conflict", "below_threshold"}


def true_type(expected):
    return expected["exception_type"] or "MATCH"


def predicted_type(answer):
    if answer["verdict"] == "MATCH":
        return "MATCH"
    return answer["exception_type"] or "UNTYPED"  # EXCEPTION with no type (Python fallback, or the bot)


def caught(expected_type, answer, weights):
    """ReconEval R_w rule: weight >= 0.9 -> any non-MATCH flag counts; otherwise the exact type."""
    if weights[expected_type] >= 0.9:
        return answer["verdict"] != "MATCH"
    return predicted_type(answer) == expected_type


def score_row(expected, answer, weights, cost=0.0, latency=0.0):
    """One case -> the 0/1 facts every metric is built from."""
    t = true_type(expected)
    exc = t != "MATCH"
    return {
        "stratum": t,
        "verdict_ok": answer["verdict"] == expected["verdict"],
        "type_ok": predicted_type(answer) == t,
        "proposed_resolution_ok": answer.get("proposed_resolution") == expected["resolution"],
        "final_resolution_ok": answer.get("resolution") == expected["resolution"],
        "is_exception": exc,
        "flagged": answer["verdict"] != "MATCH",
        "rw_weight": weights[t] if exc else 0.0,
        "caught": exc and caught(t, answer, weights),
        "escalated": answer.get("resolution") == "escalate",
        "escalated_uncertain": answer.get("escalation_reason") in UNCERTAIN,
        "cost_usd": cost,
        "latency_s": latency,
    }


# metric name -> (numerator, denominator) for one scored row
RATIOS = {
    "verdict_accuracy": lambda r: (r["verdict_ok"], 1),
    "type_accuracy": lambda r: (r["type_ok"], 1),
    "resolution_accuracy_proposed": lambda r: (r["proposed_resolution_ok"], 1),
    "resolution_accuracy_final": lambda r: (r["final_resolution_ok"], 1),
    "r_w": lambda r: (r["rw_weight"] * r["caught"], r["rw_weight"]),
    "flag_precision": lambda r: (r["flagged"] and r["is_exception"], r["flagged"]),
    "flag_recall": lambda r: (r["flagged"] and r["is_exception"], r["is_exception"]),
    "escalation_rate": lambda r: (r["escalated"], 1),
    "uncertain_escalation_rate": lambda r: (r["escalated_uncertain"], 1),
    # "correct" = verdict and type both right (what confidence measures, D22)
    "accuracy_not_escalated": lambda r: (r["verdict_ok"] and r["type_ok"] and not r["escalated_uncertain"],
                                         not r["escalated_uncertain"]),
    "cost_usd_per_case": lambda r: (r["cost_usd"], 1),
    "latency_s_per_case": lambda r: (r["latency_s"], 1),
}


def ratio(rows, pop_weight, fn):
    num = den = 0.0
    for r in rows:
        n, d = fn(r)
        num += pop_weight[r["stratum"]] * n
        den += pop_weight[r["stratum"]] * d
    return num / den if den else None


def estimates(rows, pop_weight):
    out = {name: ratio(rows, pop_weight, fn) for name, fn in RATIOS.items()}
    p, r = out["flag_precision"], out["flag_recall"]
    out["flag_f1"] = 2 * p * r / (p + r) if p and r else 0.0
    return out


def population_weights(sample_counts, population_counts):
    return {t: population_counts[t] / n for t, n in sample_counts.items()}


def stratified_resample(units, rng):
    """Resample units (anything with a "stratum") with replacement, within each stratum."""
    by = {}
    for u in units:
        by.setdefault(u["stratum"], []).append(u)
    return [rng.choice(g) for g in by.values() for _ in g]


def bootstrap(units, stat, reps=2000, seed=28):
    """95% percentile interval of stat(resampled units), resampling within strata."""
    rng = random.Random(seed)
    values = sorted(v for v in (stat(stratified_resample(units, rng)) for _ in range(reps)) if v is not None)
    if not values:
        return None
    return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]


def with_intervals(rows, pop_weight, reps=2000):
    """{metric: {"value", "ci"}} with stratified-bootstrap 95% intervals."""
    point = estimates(rows, pop_weight)
    return {m: {"value": v, "ci": bootstrap(rows, lambda s, m=m: estimates(s, pop_weight)[m], reps)}
            for m, v in point.items()}


def paired_difference(pairs, pop_weight, metric, reps=2000):
    """with-skills minus without-skills on the same cases. pairs: [{"stratum", "a", "b"}]."""
    def diff(sample):
        a = estimates([p["a"] for p in sample], pop_weight)[metric]
        b = estimates([p["b"] for p in sample], pop_weight)[metric]
        return None if a is None or b is None else a - b
    return {"value": diff(pairs), "ci": bootstrap(pairs, diff, reps)}


def calibrate(points, target):
    """Lowest threshold at which kept answers are >= target correct (D28: confidence; D29: score).

    points: [(value, correct, weight)] for answers not already escalated for another uncertain
    reason; weight is the population weight (1 for a plain count). An answer is kept when
    value >= threshold. Returns None if no threshold reaches the target.
    """
    for t in sorted({v for v, _, _ in points}):
        kept = [(ok, w) for v, ok, w in points if v >= t]
        accuracy = sum(w for ok, w in kept if ok) / sum(w for _, w in kept)
        if accuracy >= target:
            return {"threshold": t, "kept": len(kept), "kept_weight": sum(w for _, w in kept),
                    "accuracy": accuracy}
    return None
