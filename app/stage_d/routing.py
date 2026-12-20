"""D34: fit and report the field-feature routing score on saved runs. No model calls.

  fit        three numbers (intercept, field agreement, process) by L2-regularised logistic regression
             on the 100 saved TRAIN calibration runs: does the answer have the right verdict and type?
  calibrate  the lowest score at which >= 95% (and >= 90%) of the answers it lets through are right
  crossval   5 folds: fit + calibrate on 4/5 of TRAIN, route the held-out 1/5 (an overfitting check)
  report     TRAIN, and the saved EVAL runs (follow-up check after seeing EVAL), for the new score at
             both cut-offs and for the old D29 score, with the same definitions

"Escalated" here means sent to a person for any reason (policy, skill conflict, validation, score).
Expected answers are only read in this module and in report.py, never by the agent.
"""

import math

from app.agent.policy import load_policy
from app.agent.validate import reroute
from app.stage_d.metrics import calibrate, predicted_type, true_type
from app.stage_d.report import snapshot_rows

LAMBDA = 1.0          # L2 penalty on the two weights (not the intercept); fixed before fitting
TARGETS = (0.95, 0.90)
DEPLOYED = "0.9"      # D34: 95% did not hold in TRAIN cross-validation (88.5%), 90% did (93.2%)
DANGEROUS = {"COUNTERPARTY_MISMATCH", "BENEFICIARY_MISMATCH"}  # money may go to the wrong party
FOLDS = 5
POLICY = load_policy()


def scored(r):
    """One saved run -> its five score parts, field features, and the facts every metric needs."""
    from app.agent.score import routing_score

    target, bank = snapshot_rows(r["snapshot"])
    s = routing_score(r["answer"], r["retries"], r["skill_conflicts"], r["queries_used"], target, bank, None)
    # redo Python's routing without any threshold (the D28 runs' confidence threshold had replaced
    # policy / skill-conflict reasons with below_threshold)
    a = reroute(r["answer"], POLICY, r["skill_conflicts"])
    return {"task_id": r["task_id"], "config": r["config"], "parts": s["parts"], "fields": s["fields"],
            "d29_score": s["score"], "answer": a, "verified": r["rpa_status"] == "Verified",
            "true_type": true_type(r["expected"]), "right": predicted_type(a) == true_type(r["expected"])}


def inputs(row):
    process = sum(row["parts"][p] for p in ("validation", "skill_agreement", "query_coverage", "sum_check")) / 4
    return row["parts"]["field_agreement"], process


def fit(rows, lam=LAMBDA, steps=20000, rate=1.0):
    """Logistic regression by plain gradient descent (deterministic, three numbers)."""
    b = [0.0, 0.0, 0.0]
    for _ in range(steps):
        grad = [0.0, 0.0, 0.0]
        for row in rows:
            x = (1.0, *inputs(row))
            p = 1 / (1 + math.exp(-sum(bi * xi for bi, xi in zip(b, x))))
            grad = [g + (p - row["right"]) * xi for g, xi in zip(grad, x)]
        b = [bi - rate * (g + (lam * bi if i else 0.0)) / len(rows) for i, (bi, g) in enumerate(zip(b, grad))]
    return {"intercept": round(b[0], 4), "field_agreement": round(b[1], 4), "process": round(b[2], 4)}


def score(row, weights):
    from app.agent.score import combine

    return row["d29_score"] if weights is None else combine(row["parts"], weights)


def cutoffs(rows, weights):
    """{target: calibrate() result}; only answers not already escalated for another reason are routed."""
    points = [(score(r, weights), r["right"], 1.0) for r in rows if r["answer"]["escalation_reason"] is None]
    return {str(t): calibrate(points, t) for t in TARGETS}


def escalated(row, weights, threshold):
    if row["answer"]["escalation_reason"] is not None:
        return True
    return threshold is not None and score(row, weights) < threshold


def outcome(rows, weights, threshold):
    """The numbers D34 reports for one score + cut-off on one set of runs (plain counts)."""
    esc = [escalated(r, weights, threshold) for r in rows]
    kept = [r for r, e in zip(rows, esc) if not e]
    verified = [e for r, e in zip(rows, esc) if r["verified"]]
    wrong = [r for r in kept if not r["right"]]
    return {"n": len(rows), "threshold": threshold,
            "verified": len(verified), "verified_escalated": sum(verified),
            "verified_escalated_share": sum(verified) / len(verified) if verified else None,
            "escalated": sum(esc), "escalation_rate": sum(esc) / len(rows),
            "not_escalated": len(kept), "right_not_escalated": len(kept) - len(wrong),
            "accuracy_not_escalated": (len(kept) - len(wrong)) / len(kept) if kept else None,
            "wrong_not_escalated": len(wrong),
            "wrong_rate_not_escalated": len(wrong) / len(kept) if kept else None,
            "wrong_not_escalated_types": sorted(f"{r['true_type']} called {predicted_type(r['answer'])}" for r in wrong),
            "dangerous": sum(r["true_type"] in DANGEROUS for r in rows),
            "dangerous_slipped": sum(r["true_type"] in DANGEROUS for r in wrong)}


def crossval(rows):
    """Held-out routing: rows are in round-robin type order, so index % 5 gives stratified folds."""
    held = {str(t): [] for t in TARGETS}
    for k in range(FOLDS):
        train = [r for i, r in enumerate(rows) if i % FOLDS != k]
        test = [r for i, r in enumerate(rows) if i % FOLDS == k]
        weights = fit(train)
        for t, found in cutoffs(train, weights).items():
            held[t] += [(r, weights, found["threshold"] if found else None) for r in test]
    out = {}
    for t, triples in held.items():
        kept = [r for r, w, th in triples if not escalated(r, w, th)]
        out[t] = {"not_escalated": len(kept), "right_not_escalated": sum(r["right"] for r in kept),
                  "accuracy_not_escalated": sum(r["right"] for r in kept) / len(kept) if kept else None,
                  "dangerous_slipped": sum(r["true_type"] in DANGEROUS and not r["right"] for r in kept)}
    return out


def weighted(rows, weights, threshold, eval_counts):
    """Escalation rate and accuracy of non-escalated, weighted from the stratified sample to the EVAL mix."""
    n = {}
    for r in rows:
        n[r["true_type"]] = n.get(r["true_type"], 0) + 1
    w = {t: eval_counts[t] / c for t, c in n.items()}
    esc = [(r, escalated(r, weights, threshold)) for r in rows]
    kept = sum(w[r["true_type"]] for r, e in esc if not e)
    return {"escalation_rate": sum(w[r["true_type"]] for r, e in esc if e) / sum(w[r["true_type"]] for r in rows),
            "accuracy_not_escalated": (sum(w[r["true_type"]] for r, e in esc if not e and r["right"]) / kept
                                       if kept else None)}


def build(calibration_runs, eval_runs, eval_counts, d29_threshold):
    """Everything D34 records: fitted weights, cut-offs, cross-validation, TRAIN and EVAL outcomes."""
    train = [scored(r) for r in calibration_runs]
    weights = fit(train)
    found = cutoffs(train, weights)
    deployed = found[DEPLOYED]["threshold"] if found[DEPLOYED] else None
    configs = {"d34_90": (weights, found["0.9"]["threshold"] if found["0.9"] else None),
               "d34_95": (weights, found["0.95"]["threshold"] if found["0.95"] else None),
               "d29": (None, d29_threshold)}
    by_task = {}
    for r in eval_runs:
        by_task.setdefault(r["task_id"], {})[r["config"]] = r
    paired = {t: v for t, v in by_task.items() if len(v) == 2}  # same paired set as D28 / D29
    evals = {c: [scored(v[c]) for v in paired.values()] for c in ("skills", "no_skills")}
    return {
        "decision": "D34", "model_calls": 0, "lambda": LAMBDA, "weights": weights,
        "threshold": deployed, "deployed_target": float(DEPLOYED), "cutoffs": found,
        "train": {"source": "100 saved TRAIN calibration runs (D28), skill v2",
                  "field_agreement_vs_right": {f"agree={int(a)} right={int(k)}": sum(
                      r["parts"]["field_agreement"] == a and r["right"] == k for r in train)
                      for a in (1.0, 0.0) for k in (True, False)},
                  "crossval_5_fold": crossval(train),
                  "outcomes": {c: outcome(train, w, th) for c, (w, th) in configs.items()}},
        "eval": {"label": "follow-up check after seeing EVAL (official results: D28, commit b18c2b1)",
                 "source": f"{len(paired)} paired saved EVAL runs (D28), per config",
                 "outcomes": {cfg: {c: outcome(rows, w, th) for c, (w, th) in configs.items()}
                              for cfg, rows in evals.items()},
                 "weighted_to_eval_mix": {cfg: {c: weighted(rows, w, th, eval_counts) for c, (w, th) in configs.items()}
                                          for cfg, rows in evals.items()}},
    }


NAMES = {"d34_90": "D34 score, 90% cut-off (deployed)", "d34_95": "D34 score, 95% cut-off",
         "d29": "D29 score (fallback)"}


def pct(v):
    return "n/a" if v is None else f"{100 * v:.1f}%"


def table(outcomes):
    lines = ["| Score | Cut-off | Verified escalated | Escalated (all) | Right of not escalated | "
             "Wrong of not escalated | Dangerous slipped through |", "|---|---|---|---|---|---|---|"]
    for c, o in outcomes.items():
        lines.append(f"| {NAMES[c]} | {o['threshold']} | {o['verified_escalated']}/{o['verified']} "
                     f"({pct(o['verified_escalated_share'])}) | {o['escalated']}/{o['n']} ({pct(o['escalation_rate'])}) | "
                     f"{o['right_not_escalated']}/{o['not_escalated']} ({pct(o['accuracy_not_escalated'])}) | "
                     f"{o['wrong_not_escalated']} ({pct(o['wrong_rate_not_escalated'])}) | "
                     f"{o['dangerous_slipped']} of {o['dangerous']} |")
    return lines


def markdown(d):
    w = d["weights"]
    lines = [f"Weights (TRAIN, lambda {d['lambda']}): intercept {w['intercept']}, field agreement "
             f"{w['field_agreement']}, process {w['process']}. Deployed cut-off {d['threshold']} ({pct(d['deployed_target'])} target).",
             f"Field agreement vs right on TRAIN: {d['train']['field_agreement_vs_right']}", "",
             "TRAIN (100 runs):", *table(d["train"]["outcomes"]), "",
             "TRAIN 5-fold cross-validation (held-out routing): " + "; ".join(
                 f"target {t}: {v['right_not_escalated']}/{v['not_escalated']} right ({pct(v['accuracy_not_escalated'])}), "
                 f"{v['dangerous_slipped']} dangerous slipped" for t, v in d["train"]["crossval_5_fold"].items())]
    for cfg, outs in d["eval"]["outcomes"].items():
        lines += ["", f"EVAL, {cfg} ({d['eval']['label']}):", *table(outs)]
        lines.append("Weighted to the EVAL mix: " + "; ".join(
            f"{NAMES[c]}: escalated {pct(v['escalation_rate'])}, right of not escalated {pct(v['accuracy_not_escalated'])}"
            for c, v in d["eval"]["weighted_to_eval_mix"][cfg].items()))
    return "\n".join(lines)
