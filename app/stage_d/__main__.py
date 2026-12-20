"""Stage D command line (DECISIONS.md D17, D28). Run the steps in this order:

  python -m app.stage_d calibrate --cap 6   100 stratified TRAIN cases, skills on, no threshold;
                                            finds the 95% / 90% escalation thresholds (TRAIN only)
  python -m app.stage_d eval --cap 6        150 stratified EVAL cases, with and without skills, using
                                            the TRAIN threshold from calibration.json (nothing tuned here)
  python -m app.stage_d bot                 rules-only bot on all 800 EVAL cases (no model, free)
  python -m app.stage_d judge --cap 6       blinded judge on 20 explanations
  python -m app.stage_d report              tables + data/stage_d/summary.json
  python -m app.stage_d routing             D34: fit the field-feature routing score on the saved TRAIN
                                            runs, report TRAIN + saved EVAL runs (no model calls)
  python -m app.stage_d citations           D35: re-check saved runs' citations (strict table-row rule)

The investigator only sees each case's ledger.csv / bank.csv / bot.json (written by
app.skills.cases.write_case). Expected answers stay in this process and in output/stage_d/*.jsonl.
--cap is a hard limit on the estimated spend of all Stage D steps together: a case is only started
if spent + (running cases + 1) x the most expensive case so far (x1.5) stays under the cap.
"""

import argparse
import csv
import json
import random
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from dotenv import load_dotenv

from app.agent import config
from app.skills.cases import demo_task_ids, rpa_status, sample, type_of, write_case

OUT = Path("output/stage_d")
SAVE = Path("data/stage_d")  # committed: summary + compact predictions
TYPES = ["MATCH", "AMOUNT_MISMATCH", "FX_CONVERSION_ERROR", "BENEFICIARY_MISMATCH",
         "COUNTERPARTY_MISMATCH", "VALUE_DATE_MISMATCH", "MISSING_MESSAGE", "PARTIAL_MATCH",
         "DUPLICATE", "FIELD_CORRUPTION"]
CALIBRATION_PER_TYPE, EVAL_PER_TYPE, JUDGED = 10, 15, 20
SEEDS = {"calibration": 401, "eval": 402, "judge": 403}
JUDGE_RESERVE = 0.20  # kept free for the judge while calibrate/eval run
WEIGHTS = "data/raw/recon-eval-weights.json"


def load_split(name):
    from datasets import load_from_disk

    return load_from_disk("data/raw/recon-eval")[name]


def skill_task_ids():
    """TRAIN cases any skill version learned from or was tested on (never reused for calibration)."""
    ids = set()
    for path in Path("skills").glob("*/v*.json"):
        s = json.loads(path.read_text())
        ids |= set(s["sources"]["learn_task_ids"])
        ids |= {t["task_id"] for kind in ("positive", "counterexample") for t in s["tests"][kind]}
    return ids


def calibration_items(train):
    """The 100 TRAIN calibration cases (D28): 10 per type, never demo or skill cases."""
    exclude = demo_task_ids() | skill_task_ids()
    return round_robin(sample(train, {t: CALIBRATION_PER_TYPE for t in TYPES}, SEEDS["calibration"], exclude))


def round_robin(items):
    """Interleave types (MATCH, AMOUNT, ..., MATCH, AMOUNT, ...) so a stop at the cap stays stratified."""
    by = {t: [i for i in items if type_of(i) == t] for t in TYPES}
    return [g[k] for k in range(max(map(len, by.values()))) for g in by.values() if k < len(g)]


def expected(item):
    e = item["expected"]
    return {"verdict": e["verdict"], "exception_type": e["exception_type"],
            "resolution": e["resolution"], "severity": e["severity"]}


def read_jsonl(path):
    path = Path(path)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def spent():
    """Estimated USD spent by every Stage D step so far."""
    return sum(r["cost_usd"] for name in ("calibration", "eval", "judge")
               for r in read_jsonl(OUT / f"{name}.jsonl"))


# ---- running the investigator -------------------------------------------------------------

def investigate(provider, job, threshold):
    from app.agent.run import investigate_all

    d = job["case"]["dir"]
    result, _ = next(investigate_all(provider, f"{d}/ledger.csv", f"{d}/bank.csv", f"{d}/bot.json",
                                     f"{d}/{job['config']}", active_skills=job["skills"],
                                     threshold=threshold))
    return {"key": job["key"], "task_id": job["item"]["task_id"], "config": job["config"],
            "difficulty": job["item"]["difficulty"], "expected": expected(job["item"]),
            "rpa_status": result["rpa_status"], "answer": result["answer"],
            "skills": result["skills"], "skill_conflicts": result["skill_conflicts"],
            "retries": len(result["validation_notes"]), "queries_used": result["queries_used"],
            "score_parts": result.get("score_parts"),
            "budget": result["budget"], "snapshot": result["snapshot"], "threshold": threshold,
            "model": config.ROLES["investigator"], "calls": len(result["calls"]),
            "cost_usd": round(sum(c["cost_usd"] for c in result["calls"]), 6),
            "latency_s": result["latency_s"]}


def run_jobs(jobs, out_path, limit, threshold, workers, spent_before):
    """Run jobs in order, a few at a time, appending one line per finished job. Resumable.

    Stops starting jobs once spent_before + spend so far + a worst-case allowance for the running
    jobs would pass `limit` (USD)."""
    from app.agent.provider import OpenAIProvider

    provider = OpenAIProvider(config.MODELS[config.ROLES["investigator"]])
    done = {r["key"] for r in read_jsonl(out_path)}
    todo = [j for j in jobs if j["key"] not in done]
    total, worst = spent_before, 0.05
    print(f"{len(done)} already done, {len(todo)} to run. Spent so far ${total:.4f}, stop at ${limit:.2f}.")
    stopped = False
    with ThreadPoolExecutor(workers) as pool, open(out_path, "a") as out:
        running = {}
        while todo or running:
            while todo and len(running) < workers and not stopped:
                if total + (len(running) + 1) * worst * 1.5 > limit:
                    stopped = True
                    break
                job = todo.pop(0)
                running[pool.submit(investigate, provider, job, threshold)] = job
            if not running:
                break
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for f in finished:
                job = running.pop(f)
                try:
                    rec = f.result()
                except Exception as e:  # API error: not recorded, so a rerun retries it
                    total += worst  # count the worst case, since part of it may have been spent
                    print(f"  ERROR {job['key']}: {e!r}", flush=True)
                    continue
                total += rec["cost_usd"]
                worst = max(worst, rec["cost_usd"])
                out.write(json.dumps(rec) + "\n")
                out.flush()
                a = rec["answer"]
                print(f"  {rec['key']:34} {rec['expected']['exception_type'] or 'MATCH':21} -> "
                      f"{a['exception_type'] or a['verdict']:21} conf {a['confidence']:.2f} "
                      f"{a['escalation_reason'] or '':17} ${rec['cost_usd']:.4f} total ${total:.3f}", flush=True)
    if stopped:
        print(f"\nSPEND CAP REACHED: stopped with {len(todo)} jobs not started (spent ${total:.4f}).")
    return not stopped


def make_jobs(items, folder, configs, skills=None):
    from app.agent.skills import load_active

    skills = skills or {"skills": load_active(), "no_skills": []}
    jobs = []
    for n, item in enumerate(items):
        case = write_case(item, OUT / folder / item["task_id"])
        order = configs if n % 2 == 0 else configs[::-1]  # alternate which config starts first
        jobs += [{"key": f"{folder}:{item['task_id']}:{c}", "item": item, "case": case, "config": c,
                  "skills": skills[c]} for c in order]
    return jobs


def calibrate_cmd(args):
    from app.stage_d.metrics import UNCERTAIN, calibrate, predicted_type, true_type

    exclude = demo_task_ids() | skill_task_ids()
    items = calibration_items(load_split("train"))
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Calibration: {len(items)} TRAIN cases ({len(exclude)} demo/skill cases excluded), skills on.")
    run_jobs(make_jobs(items, "calibration", ["skills"]), OUT / "calibration.jsonl", args.cap - JUDGE_RESERVE,
             None, args.workers, spent())

    recs = read_jsonl(OUT / "calibration.jsonl")
    points = [(r["answer"]["confidence"],
               predicted_type(r["answer"]) == true_type(r["expected"]), 1.0)
              for r in recs if r["answer"]["escalation_reason"] not in UNCERTAIN]
    out = {"cases": len(recs), "split": "train", "config": "skills", "model": config.ROLES["investigator"],
           "pool": len(points), "pool_accuracy": sum(ok for _, ok, _ in points) / len(points),
           "escalated_for_other_reasons": len(recs) - len(points),
           "targets": {}}
    for target in (0.95, 0.90):
        found = calibrate(points, target)
        if found:
            found["coverage"] = found["kept"] / len(recs)  # share of ALL cases handled without a human
        out["targets"][str(target)] = found
        print(f"Target {target:.0%}: {found or 'not reachable'}")
    (OUT / "calibration.json").write_text(json.dumps(out, indent=2))


def eval_cmd(args):
    cal = json.loads((OUT / "calibration.json").read_text())
    found = cal["targets"]["0.95"] or cal["targets"]["0.9"]
    threshold = found["threshold"] if found else None
    items = round_robin(sample(load_split("eval"), {t: EVAL_PER_TYPE for t in TYPES}, SEEDS["eval"], set()))
    print(f"EVAL: {len(items)} cases x 2 configs, threshold {threshold} (from TRAIN calibration).")
    run_jobs(make_jobs(items, "eval", ["skills", "no_skills"]), OUT / "eval.jsonl", args.cap - JUDGE_RESERVE,
             threshold, args.workers, spent())


# ---- D29: Python routing score and skill v3 --------------------------------------------------

def calibrate_score_cmd(args):
    """Calibrate the score threshold on the saved TRAIN calibration runs. No model calls."""
    from app.stage_d.report import record_score
    from app.stage_d.metrics import UNCERTAIN, calibrate, population_weights, predicted_type, true_type

    recs = read_jsonl(OUT / "calibration.jsonl")
    counts = Counter(true_type(r["expected"]) for r in recs)
    train_mix = population_weights(counts, Counter(type_of(i) for i in load_split("train")))
    other = UNCERTAIN - {"below_threshold"}  # escalated anyway, whatever the score
    rows = [(record_score(r)["score"], predicted_type(r["answer"]) == true_type(r["expected"]),
             train_mix[true_type(r["expected"])], r["answer"]["escalation_reason"] in other) for r in recs]
    out = {"cases": len(recs), "split": "train", "source": "saved calibration runs (D28), skill v2",
           "score": "app/agent/score.py", "model_calls": 0, "weightings": {}}
    for name, weight in (("stratified sample", lambda w: 1.0), ("TRAIN type mix", lambda w: w)):
        points = [(v, ok, weight(w)) for v, ok, w, esc in rows if not esc]
        total = sum(weight(w) for _, _, w, _ in rows)
        res = {}
        for target in (0.95, 0.90):
            found = calibrate(points, target)
            if found:
                found["coverage"] = found["kept_weight"] / total  # share of ALL cases with no human
            res[str(target)] = found
            print(f"{name:18} target {target:.0%}: {found or 'not reachable'}")
        out["weightings"][name] = res
    chosen = out["weightings"]["stratified sample"]["0.95"]
    if chosen:  # what the deployed threshold means on TRAIN's real type mix
        kept = [(ok, w) for v, ok, w, esc in rows if not esc and v >= chosen["threshold"]]
        out["chosen_threshold_on_train_mix"] = {
            "threshold": chosen["threshold"],
            "accuracy": sum(w for ok, w in kept if ok) / sum(w for _, w in kept),
            "coverage": sum(w for _, w in kept) / sum(w for _, _, w, _ in rows)}
        print(f"Chosen {chosen['threshold']} on the TRAIN mix: {out['chosen_threshold_on_train_mix']}")
    (OUT / "calibration_score.json").write_text(json.dumps(out, indent=2))


def routing_cmd(args):
    """D34: fit the field-feature score and its cut-offs on the saved TRAIN runs, report TRAIN and the
    saved EVAL runs, and write the deployed weights to app/agent/routing_score.json. No model calls."""
    from app.stage_d import routing

    eval_counts = Counter(type_of(i) for i in load_split("eval"))
    d = routing.build(read_jsonl(OUT / "calibration.jsonl"), read_jsonl(OUT / "eval.jsonl"), eval_counts,
                      config.D29_ROUTING["threshold"])
    SAVE.mkdir(parents=True, exist_ok=True)
    (SAVE / "routing_d34.json").write_text(json.dumps(d, indent=2) + "\n")
    deployed = {"decision": "D34", "fitted_on": d["train"]["source"], "target": d["deployed_target"],
                "weights": d["weights"], "threshold": d["threshold"]}
    config.ROUTING_PATH.write_text(json.dumps(deployed, indent=2) + "\n")
    print(routing.markdown(d))
    print(f"\nWrote {SAVE / 'routing_d34.json'} and {config.ROUTING_PATH}")


def citations_cmd(args):
    """D35 follow-up: re-check saved runs' citations with the strict table-row rule. No model calls."""
    from app.stage_d.citations import check_demo, check_stage_d, summarize

    sets = {f"demo: {p}": check_demo(p) for p in ("data/saved_run/agent_results.json",
                                                    "data/saved_run/agent_results.v2.json",
                                                    "data/saved_run/before_skill.json")}
    sets |= {"TRAIN calibration (D28)": check_stage_d(read_jsonl(OUT / "calibration.jsonl")),
             "EVAL (D28, official runs)": check_stage_d(read_jsonl(OUT / "eval.jsonl")),
             "EVAL skill v3 rerun (D29)": check_stage_d(read_jsonl(OUT / "rerun_skills_v3.jsonl"))}
    out = {"decision": "D35", "label": "follow-up check; official results (D28, b18c2b1) unchanged",
           "model_calls": 0, "sets": {name: summarize(rows) for name, rows in sets.items()}}
    SAVE.mkdir(parents=True, exist_ok=True)
    (SAVE / "citations_d35.json").write_text(json.dumps(out, indent=2) + "\n")
    for name, s in out["sets"].items():
        print(f"{name:45} {s['answers']:4} answers: pass {s['pass']}, fail {s['fail']}, "
              f"unverifiable {s['unverifiable']} ({s['unverifiable_cited_rows']} rows); "
              f"cite Python-provided rows {s['citing_rows_provided_by_python']}; "
              f"old rule failing {len(s['failing_under_old_rule'])}")
        for f in s["failing"]:
            print(f"    FAIL {f['id']}: {f['failing']}")
    print(f"Wrote {SAVE / 'citations_d35.json'}")


def load_skill(name, version):
    return json.loads(Path(f"skills/{name}/v{version}.json").read_text())


def rerun_cmd(args):
    """Rerun only some EVAL types (same sampled cases as `eval`) with one skill version, own cap."""
    cal = json.loads((OUT / "calibration_score.json").read_text())
    found = cal["weightings"]["stratified sample"]["0.95"]
    threshold = found["threshold"] if found else None
    sampled = round_robin(sample(load_split("eval"), {t: EVAL_PER_TYPE for t in TYPES}, SEEDS["eval"], set()))
    items = [i for i in sampled if type_of(i) in args.types]
    skill = load_skill("reference-convention", args.skill_version)
    config_name = f"skills_v{args.skill_version}"
    out = OUT / f"rerun_{config_name}.jsonl"
    print(f"Rerun: {len(items)} EVAL cases ({', '.join(args.types)}), {config_name} "
          f"(status {skill['status']}), score threshold {threshold}, cap ${args.cap:.2f}.")
    run_jobs(make_jobs(items, "eval", [config_name], {config_name: [skill]}), out, args.cap, threshold,
             args.workers, sum(r["cost_usd"] for r in read_jsonl(out)))


def bot_cmd(args):
    """The old bot's exact-amount rule, in Python, on every EVAL case (same rule as bot/reconcile.robot)."""
    from data.adapter import to_bank_row, to_ledger_row

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "bot.jsonl", "w") as out:
        for item in load_split("eval"):
            ledger = to_ledger_row(item, "L-1")
            bank = [b for b in [to_bank_row(item, "B-1")] if b]
            status = rpa_status(ledger, bank)
            out.write(json.dumps({"task_id": item["task_id"], "expected": expected(item),
                                  "status": status}) + "\n")
    print(f"Wrote {OUT / 'bot.jsonl'}")


def judge_cmd(args):
    from app.agent.provider import OpenAIProvider
    from app.stage_d.judge import cited_rows, judge, judge_input

    recs = [r for r in read_jsonl(OUT / "eval.jsonl") if r["answer"]["escalation_reason"] != "validation_failed"]
    rng = random.Random(SEEDS["judge"])
    picked = []
    for c in ("skills", "no_skills"):
        picked += rng.sample(sorted((r for r in recs if r["config"] == c), key=lambda r: r["key"]), JUDGED // 2)
    rng.shuffle(picked)  # blind: order and ids say nothing about the configuration
    provider = OpenAIProvider(config.MODELS[config.ROLES["explanation_judge"]])
    done = {r["key"] for r in read_jsonl(OUT / "judge.jsonl")}
    total = spent()
    with open(OUT / "judge.jsonl", "a") as out, open(OUT / "judge_handgrade.csv", "w", newline="") as hg:
        w = csv.writer(hg)
        w.writerow(["id", "what the judge saw", "your grade (supported|partly|not_supported)"])
        for n, r in enumerate(picked, start=1):
            a = r["answer"]
            ids = sorted({"L-1", *a["matched_bank_ids"], *a["evidence_row_ids"]})
            target = cited_rows(r["snapshot"], ["L-1"])["ledger"][0]
            item = {"target": target, "rows": cited_rows(r["snapshot"], ids), "answer": a}
            blind_id = f"J-{n:02d}"
            w.writerow([blind_id, judge_input(item), ""])
            if r["key"] in done:
                continue
            if total + 0.05 > args.cap:
                print(f"SPEND CAP REACHED before {blind_id}.")
                break
            grade, cost = judge(provider, item)
            total += cost
            out.write(json.dumps({"id": blind_id, "key": r["key"], "config": r["config"], **grade,
                                  "judge_model": config.ROLES["explanation_judge"], "cost_usd": cost}) + "\n")
            print(f"  {blind_id} {grade['grade']:14} ${cost:.4f}", flush=True)
    print(f"Hand-grading sheet (blind): {OUT / 'judge_handgrade.csv'}")


def report_cmd(args):
    from app.stage_d.report import build, markdown

    summary, predictions = build(OUT, json.loads(Path(WEIGHTS).read_text()),
                                 Counter(type_of(i) for i in load_split("eval")), spent())
    SAVE.mkdir(parents=True, exist_ok=True)
    (SAVE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (SAVE / "eval_predictions.jsonl").write_text("".join(json.dumps(p) + "\n" for p in predictions))
    for name in ("calibration.json", "judge.jsonl", "calibration_score.json", "rerun_skills_v3.jsonl",
                 "judge_handgrade.csv"):
        if (OUT / name).exists():
            (SAVE / name).write_text((OUT / name).read_text())
    print(markdown(summary))


def main():
    parser = argparse.ArgumentParser(description="Stage D")
    parser.add_argument("step", choices=["calibrate", "eval", "bot", "judge", "report", "calibrate-score",
                                         "rerun", "routing", "citations"])
    parser.add_argument("--types", nargs="+", default=["COUNTERPARTY_MISMATCH", "FIELD_CORRUPTION", "DUPLICATE"])
    parser.add_argument("--skill-version", type=int, default=3)
    parser.add_argument("--cap", type=float, default=6.0, help="hard USD limit for all Stage D steps")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    load_dotenv()
    {"calibrate": calibrate_cmd, "eval": eval_cmd, "bot": bot_cmd, "judge": judge_cmd,
     "report": report_cmd, "calibrate-score": calibrate_score_cmd, "rerun": rerun_cmd,
     "routing": routing_cmd, "citations": citations_cmd}[args.step](args)


if __name__ == "__main__":
    main()
