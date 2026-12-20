"""Stage D report: score recorded runs against the EVAL answers (D28). Reads output/stage_d/*.jsonl."""

import csv
import json
from collections import Counter
from pathlib import Path

from app.stage_d.metrics import (paired_difference, population_weights, predicted_type, score_row,
                                 true_type, with_intervals)

HEADLINE = ["verdict_accuracy", "type_accuracy", "resolution_accuracy_proposed", "resolution_accuracy_final",
            "r_w", "flag_precision", "flag_f1", "escalation_rate", "uncertain_escalation_rate",
            "accuracy_not_escalated", "cost_usd_per_case", "latency_s_per_case"]
PAIRED = ["verdict_accuracy", "type_accuracy", "r_w", "accuracy_not_escalated", "uncertain_escalation_rate",
          "cost_usd_per_case"]


def read_jsonl(path):
    path = Path(path)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def build(out, weights, eval_counts, spent_usd):
    w = {t: v["r_w_weight"] for t, v in weights.items() if t != "_comment"} | {"MATCH": 0.0}
    calibration = json.loads((out / "calibration.json").read_text())
    runs = read_jsonl(out / "eval.jsonl")

    # Keep only cases finished in BOTH configs, so the comparison is paired (matters if the cap hit).
    by_task = {}
    for r in runs:
        by_task.setdefault(r["task_id"], {})[r["config"]] = r
    paired = {t: v for t, v in by_task.items() if len(v) == 2}
    sample_counts = Counter(true_type(v["skills"]["expected"]) for v in paired.values())
    pop = population_weights(sample_counts, eval_counts)

    scored = {c: {t: score_row(v[c]["expected"], v[c]["answer"], w, v[c]["cost_usd"], v[c]["latency_s"])
                  for t, v in paired.items()} for c in ("skills", "no_skills")}
    configs = {c: with_intervals(list(s.values()), pop) for c, s in scored.items()}
    pairs = [{"stratum": scored["skills"][t]["stratum"], "a": scored["skills"][t], "b": scored["no_skills"][t]}
             for t in paired]
    diffs = {m: paired_difference(pairs, pop, m) for m in PAIRED}

    # Description only, nothing is chosen from it: the same answers with the confidence threshold
    # switched off (below_threshold -> the proposed resolution), i.e. routing by the other reasons alone.
    def threshold_off(a):
        if a["escalation_reason"] != "below_threshold":
            return a
        return a | {"escalation_reason": None, "resolution": a["proposed_resolution"]}
    no_threshold = {c: {m: v for m, v in with_intervals(
        [score_row(v[c]["expected"], threshold_off(v[c]["answer"]), w) for v in paired.values()], pop).items()
        if m in ("resolution_accuracy_final", "escalation_rate", "uncertain_escalation_rate", "accuracy_not_escalated")}
        for c in ("skills", "no_skills")}

    bot_rows = []
    for r in read_jsonl(out / "bot.jsonl"):
        verdict = "MATCH" if r["status"] == "Verified" else "EXCEPTION"
        bot_rows.append(score_row(r["expected"], {"verdict": verdict, "exception_type": None}, w))
    bot = with_intervals(bot_rows, {t: 1.0 for t in eval_counts})
    always_exception = sum(eval_counts[t] * w[t] for t in eval_counts if w[t] >= 0.9) / \
        sum(eval_counts[t] * w[t] for t in eval_counts if t != "MATCH")

    per_type = {}
    for t in sorted(sample_counts, key=lambda t: (t != "MATCH", t)):
        row = {"n": sample_counts[t], "eval_n": eval_counts[t], "r_w_weight": w[t] if t != "MATCH" else None}
        for c in ("skills", "no_skills"):
            rows = [s for s in scored[c].values() if s["stratum"] == t]
            row[c] = {"type_ok": sum(s["type_ok"] for s in rows), "verdict_ok": sum(s["verdict_ok"] for s in rows),
                      "escalated_uncertain": sum(s["escalated_uncertain"] for s in rows)}
        b = [s for s in bot_rows if s["stratum"] == t]
        row["bot"] = {"n": len(b), "verdict_ok": sum(s["verdict_ok"] for s in b)}
        per_type[t] = row

    judged = read_jsonl(out / "judge.jsonl")
    human = {}
    if (out / "judge_handgrade.csv").exists():
        with open(out / "judge_handgrade.csv", newline="") as f:
            human = {r["id"]: r[list(r)[2]].strip() for r in csv.DictReader(f) if r[list(r)[2]].strip()}
    judge = {"n": len(judged), "model": judged[0]["judge_model"] if judged else None,
             "grades": {c: dict(Counter(j["grade"] for j in judged if j["config"] == c))
                        for c in ("skills", "no_skills")},
             "human_graded": len(human),
             "agreement": (sum(human[j["id"]] == j["grade"] for j in judged if j["id"] in human) / len(human)
                           if human else None),
             "cost_usd": round(sum(j["cost_usd"] for j in judged), 4)}

    first = next(iter(paired.values()))["skills"] if paired else {}
    summary = {
        "decision": "D28", "model": first.get("model"), "threshold": first.get("threshold"),
        "calibration": calibration,
        "sample": {"split": "eval", "cases_paired": len(paired), "per_type": dict(sample_counts),
                   "runs_recorded": len(runs), "weighted_to": "EVAL type mix (800)"},
        "configs": configs, "paired_difference_skills_minus_no_skills": diffs,
        "threshold_off_description_only": no_threshold,
        "bot": {"cases": len(bot_rows), **bot}, "always_exception_r_w": always_exception,
        "per_type": per_type, "judge": judge, "spent_usd": round(spent_usd, 4),
    }
    predictions = [{"task_id": t, "config": c, "expected": v[c]["expected"],
                    "predicted": {k: v[c]["answer"][k] for k in ("verdict", "exception_type", "confidence",
                                                                  "proposed_resolution", "resolution",
                                                                  "escalation_reason", "matched_bank_ids")},
                    "rpa_status": v[c]["rpa_status"], "cost_usd": v[c]["cost_usd"], "latency_s": v[c]["latency_s"]}
                   for t, v in sorted(paired.items()) for c in ("skills", "no_skills")]
    return summary, predictions


LABELS = {
    "verdict_accuracy": "Verdict accuracy", "type_accuracy": "Exception-type accuracy",
    "resolution_accuracy_proposed": "Resolution accuracy (proposed)",
    "resolution_accuracy_final": "Resolution accuracy (after routing)",
    "r_w": "Severity-weighted recall R_w", "flag_precision": "Flag precision", "flag_f1": "Flag F1",
    "escalation_rate": "Escalation rate (all)", "uncertain_escalation_rate": "Escalation rate (uncertain only)",
    "accuracy_not_escalated": "Accuracy of non-escalated", "cost_usd_per_case": "Cost per case (USD)",
    "latency_s_per_case": "Latency per case (s)",
}
NOT_FOR_BOT = {"resolution_accuracy_proposed", "resolution_accuracy_final", "escalation_rate",
               "uncertain_escalation_rate", "accuracy_not_escalated", "cost_usd_per_case", "latency_s_per_case"}


def fmt(m, cell):
    if cell is None or cell["value"] is None:
        return "n/a"
    v, ci = cell["value"], cell["ci"]
    if m == "cost_usd_per_case":
        return f"${v:.4f} ({ci[0]:.4f}-{ci[1]:.4f})"
    if m == "latency_s_per_case":
        return f"{v:.1f} ({ci[0]:.1f}-{ci[1]:.1f})"
    return f"{v:.3f} ({ci[0]:.3f}-{ci[1]:.3f})" if ci else f"{v:.3f}"


def markdown(s):
    n = s["sample"]["cases_paired"]
    lines = [f"Agent: {s['model']}, threshold {s['threshold']} (TRAIN), {n} paired EVAL cases, "
             f"weighted to the EVAL type mix. Bot: all {s['bot']['cases']} EVAL cases. 95% CI in brackets.", "",
             "| Metric | Agent + skills | Agent, no skills | Rules-only bot | Diff (skills - none) |",
             "|---|---|---|---|---|"]
    for m in HEADLINE:
        d = s["paired_difference_skills_minus_no_skills"].get(m)
        if d is None:
            diff = ""
        elif d["value"] is None or d["ci"] is None:
            diff = "n/a"
        elif m == "cost_usd_per_case":
            diff = f"{d['value']:+.4f}"
        else:
            diff = f"{d['value']:+.3f} ({d['ci'][0]:+.3f}..{d['ci'][1]:+.3f})"
        bot = "n/a" if m in NOT_FOR_BOT else fmt(m, s["bot"][m])
        lines.append(f"| {LABELS[m]} | {fmt(m, s['configs']['skills'][m])} | "
                     f"{fmt(m, s['configs']['no_skills'][m])} | {bot} | {diff} |")
    lines.append(f"| R_w always-EXCEPTION baseline | | | {s['always_exception_r_w']:.3f} | |")
    off = s["threshold_off_description_only"]
    for m in off["skills"]:
        lines.append(f"| *Threshold off:* {LABELS[m]} | {fmt(m, off['skills'][m])} | "
                     f"{fmt(m, off['no_skills'][m])} | | |")
    lines += ["", "| Type | n | R_w wt | Type right (skills) | Type right (none) | Escalated unc. (skills) | Bot verdict right (800) |",
              "|---|---|---|---|---|---|---|"]
    for t, r in s["per_type"].items():
        lines.append(f"| {t} | {r['n']} | {r['r_w_weight'] if r['r_w_weight'] is not None else '-'} | "
                     f"{r['skills']['type_ok']}/{r['n']} | {r['no_skills']['type_ok']}/{r['n']} | "
                     f"{r['skills']['escalated_uncertain']} | {r['bot']['verdict_ok']}/{r['bot']['n']} |")
    c = s["calibration"]
    lines += ["", f"Calibration (TRAIN, {c['cases']} cases, skills on): "
              + "; ".join(f"target {k}: " + (f"threshold {v['threshold']}, kept {v['kept']}, "
                                              f"accuracy {v['accuracy']:.3f}, coverage {v['coverage']:.2f}"
                                              if v else "not reachable") for k, v in c["targets"].items())]
    j = s["judge"]
    lines.append(f"Judge ({j['model']}, {j['n']} blinded explanations): skills {j['grades']['skills']}, "
                 f"no skills {j['grades']['no_skills']}; human-graded {j['human_graded']}"
                 + (f", agreement {j['agreement']:.2f}" if j["agreement"] is not None else ""))
    lines.append(f"Spent (estimated): ${s['spent_usd']:.4f}")
    return "\n".join(lines)
