"""Approved skills: Python runs them and gives the result to the investigator as evidence (D16, D25, D26).

Only skills with status "active" are used (a person approved them). For each item, Python checks
whether a skill applies (its applicability SQL) and, if so, runs the skill's SQL itself in the same
sandbox. The result (bank row -> signal -> what it suggests) goes into the case message as evidence.
It does not count against the query budget, and the investigator can still write its own queries.
After the answer, `conflicts` lists every place the answer contradicts a skill signal.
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


def _first_value(result, column):
    if "error" in result or not result["rows"] or column not in result["columns"]:
        return None
    return result["rows"][0][result["columns"].index(column)]


def applicable(skills, target, snapshot_path):
    """Skills whose applicability SQL returns applies = 1 for this target row."""
    return [s for s in skills
            if _first_value(run_query(snapshot_path, s["skill"]["applicability_sql"],
                                      [target[f] for f in s["skill"]["applicability_params"]],
                                      200, 2.0), "applies")]


def run_skill(s, target, snapshot_path):
    """Run one skill's SQL. Returns {"skill", "rows": [{bank_id, signal, meaning, suggests}], "error"}."""
    k = s["skill"]
    result = run_query(snapshot_path, k["sql"], [target[f] for f in k["sql_params"]], 200, 2.0)
    out = {"skill": f"{s['name']} v{s['version']}", "title": k["title"], "rows": [], "error": None}
    if "error" in result:
        return out | {"error": result["error"]}
    meanings = {i["signal"]: i for i in k["interpretations"]}
    cols = result["columns"]
    for row in result["rows"]:
        signal = row[cols.index("signal")] if "signal" in cols else None
        i = meanings.get(signal, {})
        out["rows"].append({"bank_id": row[cols.index("bank_id")] if "bank_id" in cols else None,
                            "signal": signal, "meaning": i.get("meaning", "unknown signal"),
                            "suggests": i.get("suggested_exception_type")})
    return out


def evidence_text(ev):
    """How one skill result is shown in the case message."""
    if ev["error"]:
        return f"Approved skill {ev['skill']} could not run: {ev['error']}"
    lines = [f"  {r['bank_id']}: {r['signal']}: {r['meaning']}"
             + (f" -> suggests {r['suggests']}" if r["suggests"] else "") for r in ev["rows"]]
    return (f"Python ran approved skill {ev['skill']} ({ev['title']}):\n"
            + ("\n".join(lines) or "  no bank rows"))


def conflicts(answer, evidence):
    """Skill signals on rows the answer relies on that point to a different exception type."""
    relied_on = set(answer["matched_bank_ids"]) | set(answer["evidence_row_ids"])
    return [f"{ev['skill']}: {r['bank_id']} is {r['signal']} (suggests {r['suggests']}), "
            f"but the answer says {answer['exception_type'] or answer['verdict']}"
            for ev in evidence for r in ev["rows"]
            if r["suggests"] and r["bank_id"] in relied_on and r["suggests"] != answer["exception_type"]]
