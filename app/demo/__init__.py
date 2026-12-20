"""Guided demo home page: 5 steps from the problem to the results (served by the review app at /).

Default is "Replay saved run" (data/saved_run/: a real earlier run, streamed back; no API key, no
cost). "Run live" runs the real bot / agent. This presenter page reads the answer key to show which
items are actually wrong; the review queue (/review, /item) never does, so reviewers stay unbiased.
"""

import csv
import json
import os
import re
import shutil
import sys
import urllib.request
from collections import Counter
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for

from app import db
from app.agent import config
from app.agent.skills import load_active
from app.agent.snapshot import BANK_COLUMNS, LEDGER_COLUMNS, build_snapshot, read_rows
from app.demo import jobs

bp = Blueprint("demo", __name__, template_folder="templates")

SAVED = Path("data/saved_run")
OUT = Path("output")
ANSWER_KEY = "data/demo/answer_key.csv"  # presenter view only
BANK_URL = f"http://127.0.0.1:{os.environ.get('BANK_PORT', '5001')}"
BOT_LINE = re.compile(r"transaction(\d+) (\S+) (\S+) -> (\w+)")
RESET_FILES = ["bot_results.json", "bot_metrics.json", "bot_console.log", "agent_results.json",
               "agent_trace.jsonl", "audit.db"]

STEPS = [
    ("problem", "The problem",
     "The ledger says what the company paid; the bank statement says what really moved. "
     "Reconciling means proving each ledger row has the right bank row, and spotting when it doesn't."),
    ("bot", "RPA bot",
     "The old bot opens each account, searches the exact amount, and says Verified if exactly one row "
     "shows up. It never looks at names, dates, or references."),
    ("agent", "AI agent",
     "The agent investigates every item with read-only SQL; Python re-checks every row and number it "
     "cites, and a policy table learned from training data picks the resolution."),
    ("review", "Human review",
     "Nothing is final until a person approves or rejects each suggestion, and every step is written "
     "to an append-only audit log."),
    ("learning", "Learning and results",
     "Reviewer corrections become a reusable SQL skill, used only after it passes held-out tests and a "
     "person approves it."),
]


def read_json(path, default=None):
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def answer_key():
    with open(ANSWER_KEY, newline="") as f:
        return {k["ledger_id"]: k for k in csv.DictReader(f)}


def truth(k):
    return k["exception_type"] or k["verdict"]


def bank_is_up():
    try:
        with urllib.request.urlopen(f"{BANK_URL}/health", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def progress():
    """Which steps are done, from the files on disk."""
    conn = db.connect(current_app.config["REVIEW_DB"])
    decided = conn.execute("SELECT COUNT(*) FROM audit_log WHERE kind = 'human_decision'").fetchone()[0]
    return {"problem": True, "bot": (OUT / "bot_results.json").exists(),
            "agent": (OUT / "agent_results.json").exists(), "review": decided > 0,
            "learning": bool(load_active())}


# ---- "what you will see" and the guided walkthroughs ----------------------------------

def classified_right(a, k):
    """Verdict, type and the proposed resolution match the answer key (same rule as agent_data)."""
    return (a["verdict"] == k["verdict"] and (a["exception_type"] or "") == k["exception_type"]
            and a.get("proposed_resolution", a["resolution"]) == k["resolution"])


def preview():
    """Per step, the numbers the saved replay will show (computed from the files, not typed in)."""
    keys = answer_key()
    bot = read_json(SAVED / "bot_results.json", [])
    agent = read_json(SAVED / "agent_results.json", [])
    metrics = read_json(SAVED / "bot_metrics.json", {})
    verified = [r for r in bot if r["status"] == "Verified"]
    wrong_verified = [r for r in verified if keys[r["ledger_id"]]["verdict"] != "MATCH"]
    escalated = [r for r in agent if r["answer"]["resolution"] == "escalate"]
    right = [r for r in agent if classified_right(r["answer"], keys[r["ledger_id"]])]
    sources = Counter(k["source"] for k in keys.values())
    skills = sorted(Path("skills").glob("*/v*.json"))
    rejected = sum(json.loads(p.read_text())["status"] == "rejected" for p in skills)
    active = load_active()
    return {
        "problem": [(len(keys), "ledger items"), (len(read_rows(config.BANK_CSV, ["id"])), "bank rows, some of them decoys"),
                    (sources["reconeval"], "items from ReconEval TRAIN"), (sources["handmade"], "hand-made items"),
                    (len({truth(k) for k in keys.values()}), "different answers to find")],
        "bot": [(metrics.get("actions", "-"), "browser actions"), (len(verified), "Verified"),
                (len(bot) - len(verified), "Unverified"), (len(wrong_verified), "Verified but actually an exception")],
        "agent": [(f"{len(right)}/{len(agent)}", "classified right"), (len(escalated), "sent to a person"),
                  (sum(r["queries_used"] for r in agent), "SQL queries in total"),
                  (f"${sum(c['cost_usd'] for r in agent for c in r['calls']):.2f}", f"model cost for all {len(agent)}")],
        "review": [(len(agent), "suggestions waiting"), (0, "decisions until a person makes one"),
                   (2, "choices per item: approve, or reject with a correction")],
        "learning": [(len(skills), "skill versions drafted"), (rejected, "rejected by a person"),
                     (", ".join(f"v{s['version']}" for s in active) or "-", "version in force"),
                     (eval_verdict_accuracy() or "-", "verdict accuracy on held-out EVAL")],
    }


def eval_verdict_accuracy():
    """The official D28 verdict accuracy (agent + skill) as a percentage string, or None."""
    v = (read_json(STAGE_D, {}) or {}).get("configs", {}).get("skills", {}).get("verdict_accuracy", {}).get("value")
    return f"{100 * v:.0f}%" if v is not None else None


WALKTHROUGH_NOTES = {
    "L-006": "One bank row has exactly this amount, so the bot is satisfied. But the bank posted it a day later.",
    "L-010": "No single bank row has 10,000.00, so the bot cannot match it. The money arrived in two parts.",
}


def walkthroughs():
    """Step-by-step view of L-006 and L-010 from the agent results (current run, else the saved one)."""
    results = {r["ledger_id"]: r for r in
               read_json(OUT / "agent_results.json") or read_json(SAVED / "agent_results.json", [])}
    ledger = {r["id"]: r for r in read_rows(config.LEDGER_CSV, LEDGER_COLUMNS)}
    bank = {r["id"]: r for r in read_rows(config.BANK_CSV, BANK_COLUMNS)}
    keys = answer_key()
    out = []
    for i, note in WALKTHROUGH_NOTES.items():
        r = results.get(i)
        if not r:
            continue
        a = r["answer"]
        out.append({"id": i, "note": note, "rpa_status": r["rpa_status"], "ledger": ledger[i],
                    "bank": [bank[b] for b in a["matched_bank_ids"] if b in bank], "answer": a,
                    "queries": r["scratchpad"], "checks": r["amount_checks"], "budget": r["budget"],
                    "fields": r.get("score_fields") or {}, "truth": truth(keys[i]),
                    "right": classified_right(a, keys[i]), "threshold": config.ESCALATION_THRESHOLD,
                    "cited": r.get("cited_rows")})
    return out


# ---- data for each step ---------------------------------------------------------------

def problem_data():
    ledger = read_rows(config.LEDGER_CSV, LEDGER_COLUMNS)
    bank = read_rows(config.BANK_CSV, BANK_COLUMNS)
    return {"ledger": sorted(ledger, key=lambda r: (r["account"], r["date"])),
            "bank": sorted(bank, key=lambda r: (r["account"], r["date"]))}


def bot_data():
    results = read_json(OUT / "bot_results.json", [])
    keys = answer_key()
    rows = [{**r, "truth": truth(keys[r["ledger_id"]]),
             "wrong": (r["status"] == "Verified") != (keys[r["ledger_id"]]["verdict"] == "MATCH")}
            for r in results]
    counts = Counter(r["status"] for r in results)
    log = (OUT / "bot_console.log").read_text().splitlines() if (OUT / "bot_console.log").exists() else []
    return {"rows": rows, "verified": counts["Verified"], "unverified": counts["Unverified"],
            "wrong": [r for r in rows if r["wrong"]], "metrics": read_json(OUT / "bot_metrics.json"),
            "log": log}


def agent_data():
    results = read_json(OUT / "agent_results.json", [])
    keys = answer_key()
    rows = []
    for r in results:
        a, k = r["answer"], keys[r["ledger_id"]]
        # Whether Python then sends it to a person is shown separately, so a right-but-escalated
        # item is not called wrong.
        right = classified_right(a, k)
        rows.append({"id": r["ledger_id"], "bot": r["rpa_status"], "a": a, "right": right,
                     "escalated": a["resolution"] == "escalate",
                     "truth": truth(k), "expected_resolution": k["resolution"],
                     "skills": r.get("skills", []), "queries": f"{r['queries_used']}/{r['budget']}"})
    cost = sum(c["cost_usd"] for r in results for c in r["calls"])
    return {"rows": rows, "right": sum(x["right"] for x in rows), "cost": cost,
            "escalated": [x for x in rows if x["a"]["resolution"] == "escalate"]}


def review_data():
    conn = db.connect(current_app.config["REVIEW_DB"])
    kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM audit_log GROUP BY kind").fetchall())
    decisions = Counter(json.loads(p)["decision"] for (p,) in conn.execute(
        "SELECT payload FROM audit_log WHERE kind = 'human_decision'"))
    suggestions = conn.execute(
        "SELECT COUNT(DISTINCT ledger_id) FROM audit_log WHERE kind = 'agent_suggestion'").fetchone()[0]
    return {"events": sum(kinds.values()), "suggestions": suggestions,
            "approved": decisions["approve"], "rejected": decisions["reject"]}


def learning_data():
    skills = load_active()
    before = read_json(SAVED / "before_skill.json", {})
    now = {r["ledger_id"]: r for r in read_json(OUT / "agent_results.json")
           or read_json(SAVED / "agent_results.json", [])}
    keys = answer_key()
    pairs = [{"id": i, "truth": truth(keys[i]), "before": before[i]["answer"],
              "after": now[i]["answer"] if i in now else None,
              "after_skills": now[i].get("skills", []) if i in now else [],
              "after_queries": f"{now[i]['queries_used']}/{now[i]['budget']}" if i in now else None,
              "evidence": [f"{x['bank_id']}: {x['signal']}" for e in now.get(i, {}).get("skill_evidence", [])
                           for x in e["rows"] if x["bank_id"] in now[i]["answer"]["matched_bank_ids"]]}
             for i in ("L-004", "L-008") if i in before]
    return {"skills": skills, "pairs": pairs, "stage_d": stage_d_rows()}


STAGE_D = Path("data/stage_d/summary.json")
ROUTING_D34 = Path("data/stage_d/routing_d34.json")  # D34 routing score, TRAIN + follow-up EVAL
STAGE_D_ROWS = [("Verdict accuracy", "verdict_accuracy"), ("Exception-type accuracy", "type_accuracy"),
                ("Resolution accuracy (after routing)", "resolution_accuracy_final"),
                ("Severity-weighted recall R_w", "r_w"), ("Escalated: unsure, sent to a person", "uncertain_escalation_rate"),
                ("Accuracy of items not escalated", "accuracy_not_escalated"),
                ("Cost per case", "cost_usd_per_case"), ("Latency per case (s)", "latency_s_per_case")]
BOT_ROWS = {"verdict_accuracy", "type_accuracy", "r_w"}


def stage_d_rows():
    """The Stage D results table (D28), from the committed summary; None if Stage D has not run."""
    s = read_json(STAGE_D)
    if not s:
        return None

    def cell(c, key):
        if not c or c[key]["value"] is None:
            return "n/a"
        v, ci = c[key]["value"], c[key]["ci"]
        if key == "cost_usd_per_case":
            return f"${v:.4f}"
        if key == "latency_s_per_case":
            return f"{v:.1f} [{ci[0]:.1f}, {ci[1]:.1f}]"
        return f"{v:.3f} [{ci[0]:.2f}, {ci[1]:.2f}]"
    rows = [{"label": label, "skills": cell(s["configs"]["skills"], k), "none": cell(s["configs"]["no_skills"], k),
             "bot": cell(s["bot"], k) if k in BOT_ROWS else "n/a"} for label, k in STAGE_D_ROWS]
    judged = {c: ", ".join(f"{n} {g.replace('_', ' ')}" for g, n in sorted(s["judge"]["grades"][c].items())) or "none"
              for c in ("skills", "no_skills")}
    return {"rows": rows, "s": s, "judged": judged, "d34": read_json(ROUTING_D34)}


# ---- what each run button does ---------------------------------------------------------

def bot_done(job):
    (OUT / "bot_console.log").write_text("\n".join(job.lines) + "\n")


def replay_bot_done(job):
    for name in ("bot_results.json", "bot_metrics.json"):
        shutil.copy(SAVED / name, OUT / name)
    bot_done(job)


def agent_done(job, db_path):
    """Load the agent's suggestions into the review queue (audit log)."""
    from app.review import import_results  # imported here: app.review registers this blueprint
    import_results(db.connect(db_path), OUT / "bot_results.json", OUT / "agent_results.json")


def replay_agent_done(job, db_path):
    """Rebuild the snapshots the review pages read, then load the saved answers."""
    ledger = read_rows(config.LEDGER_CSV, LEDGER_COLUMNS)
    bank = read_rows(config.BANK_CSV, BANK_COLUMNS)
    for target in ledger:
        build_snapshot(target, ledger, bank, OUT / "snapshots" / f"{target['id']}.sqlite", config.WINDOW_DAYS)
    shutil.copy(SAVED / "agent_results.json", OUT / "agent_results.json")
    agent_done(job, db_path)


def agent_replay_lines():
    lines = ["Replaying saved run (data/saved_run/agent_results.json): no API calls, no cost."]
    for r in read_json(SAVED / "agent_results.json", []):
        a = r["answer"]
        lines.append(f"{r['ledger_id']} {r['rpa_status']:<10} {a['verdict']:<9} {a['exception_type'] or '-':<20} "
                     f"{a['resolution']:<11} q={r['queries_used']}/{r['budget']}")
    return lines


def live_key():
    return bool(os.environ.get("OPENAI_API_KEY"))


# ---- routes ----------------------------------------------------------------------------

@bp.get("/")
def home():
    names = [s[0] for s in STEPS]
    step = request.args.get("step", "problem")
    if step not in names:
        abort(404)
    data = {"problem": problem_data, "bot": bot_data, "agent": agent_data,
            "review": review_data, "learning": learning_data}[step]()
    return render_template("home.html", steps=STEPS, step=step, index=names.index(step),
                           done=progress(), data=data, live_key=live_key(),
                           bank_up=bank_is_up(), job=jobs.JOBS.get(step), threshold=config.ESCALATION_THRESHOLD,
                           preview=preview()[step], walkthroughs=walkthroughs() if step == "agent" else [],
                           eval_accuracy=eval_verdict_accuracy())


@bp.post("/demo/run/<step>/<mode>")
def run(step, mode):
    if step not in ("bot", "agent") or mode not in ("replay", "live"):
        abort(404)
    if step == "agent" and not (OUT / "bot_results.json").exists():
        return jsonify({"error": "Run step 2 (the bot) first."}), 409
    OUT.mkdir(exist_ok=True)
    db_path = current_app.config["REVIEW_DB"]  # jobs run outside the request
    speed = current_app.config.get("DEMO_REPLAY_SPEED", 1.0)  # tests set 0 to skip the delays
    if step == "bot" and mode == "replay":
        lines = ["Replaying saved run (data/saved_run/bot_console.log)."] + \
            (SAVED / "bot_console.log").read_text().splitlines()
        jobs.start("bot", mode, lines=lines, delay=0.15 * speed, after=replay_bot_done)
    elif step == "bot":
        if not bank_is_up():
            return jsonify({"error": f"The bank site is not running at {BANK_URL}. Start it with make demo."}), 409
        robot = Path(sys.executable).parent / "robot"
        env = os.environ | {"HEADLESS": "false", "BASE_URL": BANK_URL}
        jobs.start("bot", mode, cmd=[str(robot), "--outputdir", "output", "bot/reconcile.robot"],
                   env=env, after=bot_done)
    elif mode == "replay":
        jobs.start("agent", mode, lines=agent_replay_lines(), delay=0.4 * speed,
                   after=lambda j: replay_agent_done(j, db_path))
    else:
        if not live_key():
            return jsonify({"error": "Missing API key: OPENAI_API_KEY. Use Replay saved run."}), 409
        jobs.start("agent", mode, cmd=[sys.executable, "-m", "app.agent.run"], env=dict(os.environ),
                   after=lambda j: agent_done(j, db_path))
    return jsonify({"started": True})


@bp.get("/demo/job/<step>")
def job(step):
    j = jobs.JOBS.get(step)
    return jsonify(j.state() if j else {"lines": [], "running": False, "ok": None, "mode": None})


@bp.post("/demo/reset")
def reset():
    if jobs.any_running():
        return jsonify({"error": "Wait for the running step to finish."}), 409
    for name in RESET_FILES:
        (OUT / name).unlink(missing_ok=True)
    shutil.rmtree(OUT / "snapshots", ignore_errors=True)
    jobs.JOBS.clear()
    return redirect(url_for("demo.home"))
