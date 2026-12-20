"""Give the investigator the approved skills that apply to an item (DECISIONS.md D16, D25).

Only skills with status "active" are used (a person approved them). Python checks whether a skill
applies by running its applicability SQL in the same sandbox. An applicable skill is shown to the
investigator as a hint: what it is for, its SQL with the parameters already filled in, and how to
read the result. The investigator runs it through query_case like any other query (it counts
against the budget) and can still write its own queries.
"""

import json
from pathlib import Path

from app.agent.sandbox import run_query

SKILLS_DIR = Path("skills")


def load_active(skills_dir=SKILLS_DIR):
    """The newest active version of each skill."""
    active = {}
    for path in sorted(Path(skills_dir).glob("*/v*.json"), key=lambda p: int(p.stem[1:])):
        s = json.loads(path.read_text())
        if s.get("status") == "active":
            active[s["name"]] = s
    return list(active.values())


def applicable(skills, target, snapshot_path):
    """Skills whose applicability SQL returns applies = 1 for this target row."""
    chosen = []
    for s in skills:
        k = s["skill"]
        gate = run_query(snapshot_path, k["applicability_sql"],
                         [target[f] for f in k["applicability_params"]], 200, 2.0)
        if "error" not in gate and gate["rows"] and "applies" in gate["columns"] \
                and gate["rows"][0][gate["columns"].index("applies")]:
            chosen.append(s)
    return chosen


def skill_text(s, target):
    """How one skill is shown in the case message."""
    k = s["skill"]
    signals = "\n".join(f"    {i['signal']}: {i['meaning']}"
                        + (f" -> suggests {i['suggested_exception_type']}" if i["suggested_exception_type"] else "")
                        for i in k["interpretations"])
    evidence = "\n".join(f"    - {e}" for e in k["evidence_requirements"])
    params = json.dumps([target[f] for f in k["sql_params"]])
    return (f"Approved skill {s['name']} v{s['version']}: {k['title']}\n"
            f"  When: {k['applies_when']}\n"
            f"  Run with query_case: sql = {k['sql']}\n  params = {params}\n"
            f"  Read the signal column:\n{signals}\n  Evidence requirements:\n{evidence}")
