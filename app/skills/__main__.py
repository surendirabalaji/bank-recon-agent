"""Stage C command line (D16).

  python -m app.skills draft reference-convention   build TRAIN cases, run the investigator,
                                                    simulate the reviewer, draft + test a skill
  python -m app.skills show reference-convention    print the newest version and its test results
  python -m app.skills approve reference-convention 1 --by NAME   activate a tested version (user only)

Skills are stored in skills/<name>/v<N>.json. A draft is never used by the investigator until a
person approves it, and approval requires all held-out tests to pass.
"""

import argparse
import json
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
    },
}


def versions(name):
    return sorted(SKILLS_DIR.glob(f"{name}/v*.json"), key=lambda p: int(p.stem[1:]))


def draft(name, reuse_corrections=False):
    from app.agent.provider import OpenAIProvider
    from app.agent.run import investigate_all
    from app.skills.cases import demo_task_ids, load_train, sample, write_case

    spec, work = SKILL_SPECS[name], Path(f"output/skills/{name}")
    train = load_train()
    used = demo_task_ids()
    learn = sample(train, spec["learn"], spec["seeds"]["learn"], used)
    used |= {i["task_id"] for i in learn}
    positives = sample(train, spec["positives"], spec["seeds"]["positives"], used)
    used |= {i["task_id"] for i in positives}
    counter = sample(train, spec["counterexamples"], spec["seeds"]["counterexamples"], used)

    def cases(items, group):
        return [write_case(i, work / group / i["task_id"]) for i in items]
    learn_cases, pos_cases, counter_cases = cases(learn, "learn"), cases(positives, "positive"), \
        cases(counter, "counterexample")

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


def show(name):
    path = versions(name)[-1]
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
        print(f"  {i['signal']:28} -> {i['suggested_exception_type'] or 'normal (no exception)':22} {i['meaning']}")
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
    print(f"\nCost: writer ${s['writer']['cost_usd']:.4f} ({s['writer']['model']}), "
          f"investigator ${s['investigator_cost_usd']:.4f}")


def approve(name, version, by):
    path = SKILLS_DIR / name / f"v{version}.json"
    s = json.loads(path.read_text())
    if not s["tests"]["passed"]:
        sys.exit(f"{name} v{version} did not pass all held-out tests; not activated.")
    s |= {"status": "active", "approved_by": by,
          "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path.write_text(json.dumps(s, indent=2) + "\n")
    print(f"Activated {name} v{version} (approved by {by}).")


def reject(name, version, by, reason):
    """Keep a version for the audit trail, marked rejected with the reason."""
    path = SKILLS_DIR / name / f"v{version}.json"
    s = json.loads(path.read_text())
    s |= {"status": "rejected", "rejected_by": by, "rejection_reason": reason,
          "rejected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path.write_text(json.dumps(s, indent=2) + "\n")
    print(f"Rejected {name} v{version}: {reason}")


def main():
    parser = argparse.ArgumentParser(description="Stage C skills")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("draft")
    d.add_argument("name", choices=sorted(SKILL_SPECS))
    d.add_argument("--reuse-corrections", action="store_true",
                   help="reuse output/skills/<name>/corrections.json instead of rerunning the investigator")
    sub.add_parser("show").add_argument("name", choices=sorted(SKILL_SPECS))
    for cmd in ("approve", "reject"):
        a = sub.add_parser(cmd)
        a.add_argument("name", choices=sorted(SKILL_SPECS))
        a.add_argument("version", type=int)
        a.add_argument("--by", required=True, help="your name, recorded with the decision")
        if cmd == "reject":
            a.add_argument("--reason", required=True)
    args = parser.parse_args()
    load_dotenv()
    {"draft": lambda: draft(args.name, args.reuse_corrections), "show": lambda: show(args.name),
     "approve": lambda: approve(args.name, args.version, args.by),
     "reject": lambda: reject(args.name, args.version, args.by, args.reason)}[args.command]()


if __name__ == "__main__":
    main()
