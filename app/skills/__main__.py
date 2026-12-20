"""Stage C command line (D16).

  python -m app.skills draft reference-convention   build TRAIN cases, run the investigator,
                                                    simulate the reviewer, draft + test a skill
  python -m app.skills show reference-convention [N]  print the newest (or Nth) version and its tests
  python -m app.skills retest reference-convention N  rerun its held-out Python tests (no model calls)
  python -m app.skills agent-test reference-convention N [--cap 0.25]   held-out agent test (D29):
                                                    with vs without the skill, flags must not vanish
  python -m app.skills approve reference-convention 1 --by NAME   activate a tested version (user only)

Skills are stored in skills/<name>/v<N>.json. A draft is never used by the investigator until a
person approves it, and approval requires all held-out tests to pass.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from app.agent import config
from app.skills.check import evaluate_skill
from app.skills.reviewer import review
from app.skills.writer import SkillDraft, draft_skill

SKILLS_DIR = Path("skills")

# What each skill is about, and which TRAIN cases teach and test it. The focus names the topic,
# not the rule: the rule has to come from the corrections (D16).
SKILL_SPECS = {
    "reference-convention": {
        "focus": "How the ledger reference relates to the statement reference in the bank "
                 "description, and what that relationship says about whether the bank row is a "
                 "normal settlement of the ledger row, a duplicate, or a data problem.",
        "learn": {"DUPLICATE": 6, "MATCH": 8, "FIELD_CORRUPTION": 3, "BENEFICIARY_MISMATCH": 2,
                  "COUNTERPARTY_MISMATCH": 1},
        # v2+ (user decision, D24): reference signals only; field checks belong in other skills.
        "scope": "Only classify how the statement reference relates to the ledger reference. Do not "
                 "check amounts, dates, currencies, names, or bank codes. Exactly one signal may "
                 "suggest an exception type (the one the reference relation itself proves); every "
                 "other signal must have suggested_exception_type null.",
        "positive_type": "DUPLICATE",
        "positives": {"DUPLICATE": 20},
        "counterexamples": {"MATCH": 8, "FIELD_CORRUPTION": 3, "BENEFICIARY_MISMATCH": 2,
                            "COUNTERPARTY_MISMATCH": 2, "AMOUNT_MISMATCH": 2, "PARTIAL_MATCH": 1,
                            "VALUE_DATE_MISMATCH": 1, "FX_CONVERSION_ERROR": 1},
        "seeds": {"learn": 101, "positives": 202, "counterexamples": 303},
        # D29: the agent's answer, not just the skill's signal, must keep flagging these types.
        "agent_tests": {"types": {"COUNTERPARTY_MISMATCH": 4, "FIELD_CORRUPTION": 4}, "seed": 505},
    },
}


def versions(name):
    return sorted(SKILLS_DIR.glob(f"{name}/v*.json"), key=lambda p: int(p.stem[1:]))


def build_cases(name):
    """Write the learning, positive, and counterexample TRAIN cases (same seeds -> same cases).

    Returns (learn, positive, counterexample, used task ids). Python only, no model calls."""
    from app.skills.cases import demo_task_ids, load_train, sample, write_case

    spec, work = SKILL_SPECS[name], Path(f"output/skills/{name}")
    train = load_train()
    used = demo_task_ids()
    groups = []
    for group, counts in (("learn", spec["learn"]), ("positive", spec["positives"]),
                          ("counterexample", spec["counterexamples"])):
        seed = spec["seeds"]["positives" if group == "positive" else
                             "counterexamples" if group == "counterexample" else "learn"]
        items = sample(train, counts, seed, used)
        used |= {i["task_id"] for i in items}
        groups.append([write_case(i, work / group / i["task_id"]) for i in items])
    return (*groups, used)


def retest(name, version):
    """Rerun a version's held-out Python tests (no model calls) and store them in its file."""
    from app.skills.writer import SkillDraft

    path = SKILLS_DIR / name / f"v{version}.json"
    s = json.loads(path.read_text())
    _, pos_cases, counter_cases, _ = build_cases(name)
    skill = SkillDraft.model_validate(s["skill"])
    s["tests"] = evaluate_skill(skill, pos_cases, counter_cases, SKILL_SPECS[name]["positive_type"],
                                f"output/skills/{name}/tests")
    s["status"] = status_after_tests(s)
    path.write_text(json.dumps(s, indent=2) + "\n")
    show(name, version)


def status_after_tests(s):
    """tested only when the Python tests and (if the skill has them) the agent tests both passed."""
    if s.get("status") in ("active", "rejected"):
        return s["status"]
    agent_ok = s.get("agent_tests", {}).get("passed", not SKILL_SPECS.get(s["name"], {}).get("agent_tests"))
    return "tested" if s["tests"]["passed"] and agent_ok else "draft"


def agent_test(name, version, cap):
    """Held-out agent test (D29): on TRAIN cases of the flag types, does the investigator's answer
    still flag the problem with the skill? Each case runs with and without the skill; the test fails
    if any case is flagged without the skill but called MATCH with it (the skill suppressed a flag)."""
    from app.agent.provider import OpenAIProvider
    from app.agent.run import investigate_all
    from app.skills.cases import load_train, sample, write_case
    from app.stage_d.__main__ import calibration_items

    spec, work = SKILL_SPECS[name]["agent_tests"], Path(f"output/skills/{name}/agent_tests")
    path = SKILLS_DIR / name / f"v{version}.json"
    s = json.loads(path.read_text())
    train = load_train()
    _, _, _, used = build_cases(name)
    used |= {i["task_id"] for i in calibration_items(train)}  # keep Stage D calibration cases separate
    items = sample(train, spec["types"], spec["seed"], used)
    provider = OpenAIProvider(config.MODELS[config.ROLES["investigator"]])
    rows, spent, worst = [], 0.0, 0.04
    for item in items:
        case = write_case(item, work / item["task_id"])
        d = case["dir"]
        row = {"task_id": item["task_id"], "expected": case["expected"]["exception_type"]}
        for label, skills in (("with_skill", [s]), ("without_skill", [])):
            saved = Path(d) / f"{label}.v{version}.json"  # resumable: a finished run is never paid twice
            if saved.exists():
                run = json.loads(saved.read_text())
            else:
                if spent + 1.5 * worst > cap:
                    sys.exit(f"Spend cap ${cap:.2f} reached after ${spent:.4f}; rerun to resume (finished runs "
                             f"are kept in {work}).")
                result, _ = next(investigate_all(provider, f"{d}/ledger.csv", f"{d}/bank.csv", f"{d}/bot.json",
                                                 f"{d}/{label}", active_skills=skills, threshold=None))
                run = {"answer": result["answer"], "cost_usd": sum(c["cost_usd"] for c in result["calls"])}
                saved.write_text(json.dumps(run))
                spent += run["cost_usd"]
                worst = max(worst, run["cost_usd"])
            a = run["answer"]
            row[label] = a["exception_type"] or a["verdict"]
        row["suppressed"] = row["without_skill"] != "MATCH" and row["with_skill"] == "MATCH"
        rows.append(row)
        print(f"  {row['task_id']:14} {row['expected']:22} with skill {row['with_skill']:22} "
              f"without {row['without_skill']:22} {'SUPPRESSED' if row['suppressed'] else ''}  ${spent:.4f}",
              flush=True)
    flagged = sum(r["with_skill"] != "MATCH" for r in rows)
    s["agent_tests"] = {"cases": rows, "flagged_with_skill": flagged,
                        "flagged_without_skill": sum(r["without_skill"] != "MATCH" for r in rows),
                        "suppressed": sum(r["suppressed"] for r in rows),
                        "passed": not any(r["suppressed"] for r in rows), "cost_usd_this_call": round(spent, 6),
                        "rule": "fail if any held-out case is flagged without the skill but MATCH with it"}
    s["status"] = status_after_tests(s)
    path.write_text(json.dumps(s, indent=2) + "\n")
    print(f"Flagged with skill {flagged}/{len(rows)}, without {s['agent_tests']['flagged_without_skill']}"
          f"/{len(rows)}, suppressed {s['agent_tests']['suppressed']}. Passed: {s['agent_tests']['passed']}. "
          f"Status: {s['status']}. Cost ${spent:.4f}")


def draft(name, reuse_corrections=False):
    from app.agent.provider import OpenAIProvider
    from app.agent.run import investigate_all
    spec, work = SKILL_SPECS[name], Path(f"output/skills/{name}")
    learn_cases, pos_cases, counter_cases, _ = build_cases(name)

    # 1. Investigator on the learning cases (it sees only the case files, never the labels).
    # --reuse-corrections: same seeds give the same cases, so reuse the saved reviewer records.
    investigator = OpenAIProvider(config.MODELS[config.ROLES["investigator"]])
    records, investigator_cost = [], 0.0
    if reuse_corrections:
        records = json.loads((work / "corrections.json").read_text())
        assert [r["task_id"] for r in records] == [c["task_id"] for c in learn_cases]
        learn_cases = []
    for case in learn_cases:
        d = case["dir"]
        result, _ = next(investigate_all(investigator, f"{d}/ledger.csv", f"{d}/bank.csv",
                                         f"{d}/bot.json", d))
        investigator_cost += sum(c["cost_usd"] for c in result["calls"])
        records.append(review(case, result))  # 2. simulated reviewer
        print(f"  {case['task_id']:14} {records[-1]['status']:5} predicted "
              f"{records[-1]['predicted']['exception_type'] or records[-1]['predicted']['verdict']}, "
              f"correct {case['expected']['exception_type'] or case['expected']['verdict']}", flush=True)
    (work / "corrections.json").write_text(json.dumps(records, indent=2))

    # 3. Skill writer drafts; 4. Python tests on held-out cases.
    writer = OpenAIProvider(config.MODELS[config.ROLES["skill_writer"]])
    focus = spec["focus"] + (f"\nScope: {spec['scope']}" if spec.get("scope") else "")
    skill, call = draft_skill(writer, focus, records)
    tests = evaluate_skill(skill, pos_cases, counter_cases, spec["positive_type"], str(work / "tests"))

    version = len(versions(name)) + 1
    out = SKILLS_DIR / name / f"v{version}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "name": name, "version": version, "status": "tested" if tests["passed"] else "draft",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "skill": skill.model_dump(), "focus": focus, "reused_corrections": reuse_corrections,
        "sources": {"reviewer": "simulated (TRAIN answer key)", "split": "train",
                    "learn_task_ids": [r["task_id"] for r in records],
                    "mistakes": sum(r["status"] == "wrong" for r in records)},
        "tests": tests, "writer": call, "investigator_cost_usd": round(investigator_cost, 6),
    }, indent=2) + "\n")
    print(f"\nWrote {out}")
    show(name)


def show(name, version=None):
    path = SKILLS_DIR / name / f"v{version}.json" if version else versions(name)[-1]
    s = json.loads(path.read_text())
    k, t = s["skill"], s["tests"]
    print(f"\n{s['name']} v{s['version']}  status: {s['status']}  ({path})")
    print(f"Learned from {len(s['sources']['learn_task_ids'])} TRAIN cases "
          f"({s['sources']['mistakes']} investigator mistakes), reviewer: {s['sources']['reviewer']}")
    print(f"\nTitle: {k['title']}\nApplies when: {k['applies_when']}")
    print(f"\nApplicability SQL (params {k['applicability_params']}):\n{k['applicability_sql']}")
    print(f"\nSkill SQL (params {k['sql_params']}):\n{k['sql']}")
    print("\nSignals:")
    for i in k["interpretations"]:
        print(f"  {i['signal']:28} -> {i['suggested_exception_type'] or 'no type implied':22} {i['meaning']}")
    print("\nEvidence requirements:\n  - " + "\n  - ".join(k["evidence_requirements"]))
    print(f"\nRationale: {k['rationale']}")
    print(f"\nHeld-out tests: positives {t['positive_pass_rate']:.0%} ({len(t['positive'])}), "
          f"counterexamples {t['counterexample_pass_rate']:.0%} ({len(t['counterexample'])}), "
          f"static errors {t['static_errors'] or 'none'}")
    for kind in ("positive", "counterexample"):
        for r in t[kind]:
            if not r["passed"]:
                print(f"  FAIL {kind:14} {r['task_id']:14} expected "
                      f"{r['expected']['exception_type'] or r['expected']['verdict']}, "
                      f"skill said {r['suggested']}, signals {r['signals']} {r['error'] or ''}")
    if s.get("agent_tests"):
        a = s["agent_tests"]
        print(f"Agent test: flagged with skill {a['flagged_with_skill']}/{len(a['cases'])}, without "
              f"{a['flagged_without_skill']}/{len(a['cases'])}, suppressed {a['suppressed']}, passed {a['passed']}")
    if s.get("writer"):
        print(f"\nCost: writer ${s['writer']['cost_usd']:.4f} ({s['writer']['model']}), "
              f"investigator ${s['investigator_cost_usd']:.4f}")
    else:
        print(f"\nWritten by hand: {s.get('author', '')}")


def audit_log():
    """The review app's append-only audit log (D35: skill decisions are written there too)."""
    from app import db

    return db.connect(os.environ.get("REVIEW_DB", "output/audit.db"))


def approve(name, version, by):
    """Activate a tested version; any older active version of the skill becomes superseded (D35)."""
    from app.skills.audit import record

    skills_dir = SKILLS_DIR
    path = skills_dir / name / f"v{version}.json"
    s = json.loads(path.read_text())
    if not s["tests"]["passed"]:
        sys.exit(f"{name} v{version} did not pass all held-out tests; not activated.")
    if SKILL_SPECS.get(name, {}).get("agent_tests") and not s.get("agent_tests", {}).get("passed"):
        sys.exit(f"{name} v{version} has no passing held-out agent test (agent-test); not activated.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    s |= {"status": "active", "approved_by": by, "approved_at": now}
    path.write_text(json.dumps(s, indent=2) + "\n")
    conn = audit_log()
    record(conn, name, version, "approve", by, now)
    for older in sorted(skills_dir.glob(f"{name}/v*.json")):
        n, o = int(older.stem[1:]), json.loads(older.read_text())
        if n < version and o.get("status") == "active":
            o |= {"status": "superseded", "superseded_by": version, "superseded_at": now}
            older.write_text(json.dumps(o, indent=2) + "\n")
            record(conn, name, n, "supersede", by, now, f"superseded by v{version}")
            print(f"{name} v{n} is now superseded.")
    print(f"Activated {name} v{version} (approved by {by}); logged in the audit log.")


def reject(name, version, by, reason):
    """Keep a version for the audit trail, marked rejected with the reason."""
    from app.skills.audit import record

    path = SKILLS_DIR / name / f"v{version}.json"
    s = json.loads(path.read_text())
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    s |= {"status": "rejected", "rejected_by": by, "rejection_reason": reason, "rejected_at": now}
    path.write_text(json.dumps(s, indent=2) + "\n")
    record(audit_log(), name, version, "reject", by, now, reason)
    print(f"Rejected {name} v{version}: {reason}")


def main():
    parser = argparse.ArgumentParser(description="Stage C skills")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("draft")
    d.add_argument("name", choices=sorted(SKILL_SPECS))
    d.add_argument("--reuse-corrections", action="store_true",
                   help="reuse output/skills/<name>/corrections.json instead of rerunning the investigator")
    sh = sub.add_parser("show")
    sh.add_argument("name", choices=sorted(SKILL_SPECS))
    sh.add_argument("version", type=int, nargs="?")
    rt = sub.add_parser("retest")
    rt.add_argument("name", choices=sorted(SKILL_SPECS))
    rt.add_argument("version", type=int)
    at = sub.add_parser("agent-test")
    at.add_argument("name", choices=sorted(SKILL_SPECS))
    at.add_argument("version", type=int)
    at.add_argument("--cap", type=float, default=0.25, help="USD limit for this test")
    for cmd in ("approve", "reject"):
        a = sub.add_parser(cmd)
        a.add_argument("name", choices=sorted(SKILL_SPECS))
        a.add_argument("version", type=int)
        a.add_argument("--by", required=True, help="your name, recorded with the decision")
        if cmd == "reject":
            a.add_argument("--reason", required=True)
    args = parser.parse_args()
    load_dotenv()
    {"draft": lambda: draft(args.name, args.reuse_corrections), "show": lambda: show(args.name, args.version),
     "retest": lambda: retest(args.name, args.version),
     "agent-test": lambda: agent_test(args.name, args.version, args.cap),
     "approve": lambda: approve(args.name, args.version, args.by),
     "reject": lambda: reject(args.name, args.version, args.by, args.reason)}[args.command]()


if __name__ == "__main__":
    main()
