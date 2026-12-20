"""D35 follow-up: re-check the citations of saved runs with the stricter "retrieved as a table row" rule.

No model calls, and no official number changes: this only asks, for each saved answer, whether every
cited row was either returned as a table row by one of the agent's saved queries (replayed on the run's
own snapshot and on its shadow copy) or provided by Python (the target row, approved-skill evidence).

A run whose SQL was not saved (all Stage D runs, and before_skill.json) cannot be replayed: its cited
rows are split into "provided by Python" and "needs agent retrieval, cannot be re-checked".
"""

import json
import sqlite3
import tempfile
from pathlib import Path

from app.agent import config
from app.agent.investigate import row_ids_in
from app.agent.sandbox import ShadowSnapshot, run_query
from app.agent.skills import applicable, run_skill
from app.agent.snapshot import BANK_COLUMNS, LEDGER_COLUMNS, build_snapshot, read_rows
from app.stage_d.report import snapshot_rows

LIMITS = (config.MAX_ROWS, config.QUERY_SECONDS)


def cited_ids(record):
    a = record["answer"]
    cited = set(a.get("evidence_row_ids", [])) | set(a.get("matched_bank_ids", []))
    cited |= {op["row_id"] for c in record.get("amount_checks") or [] for op in c["operands"]}
    return cited


def known_ids(snapshot):
    conn = sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True)
    try:
        return {i for t in ("ledger", "bank", "ledger_history") for (i,) in conn.execute(f"SELECT id FROM {t}")}
    finally:
        conn.close()


def skill_rows(record, target, snapshot):
    """Rows Python showed the agent from approved skills: saved with the run, else recomputed."""
    if "skill_evidence" in record:
        return {r["bank_id"] for ev in record["skill_evidence"] for r in ev["rows"]}
    skills = []
    for label in record.get("skills", []):  # e.g. "reference-convention v2"
        name, version = label.rsplit(" v", 1)
        skills.append(json.loads(Path(f"skills/{name}/v{version}.json").read_text()))
    return {r["bank_id"] for s in applicable(skills, target, snapshot) for r in run_skill(s, target, snapshot)["rows"]}


def check(record, snapshot, target):
    """One saved answer -> {"status", cited rows by source}. status: pass | fail | unverifiable."""
    known = known_ids(snapshot)
    provided = ({target["id"]} | skill_rows(record, target, snapshot)) & known
    cited = cited_ids(record)
    queries = record.get("scratchpad")
    out = {"cited": sorted(cited), "provided_by_python": sorted(cited & provided)}
    if queries is None:
        rest = sorted(cited - provided)
        return out | {"status": "unverifiable" if rest else "pass", "needs_agent_retrieval": rest}
    retrieved, loose = set(), set()
    shadow = ShadowSnapshot(snapshot)
    try:
        for q in queries:
            if q["outcome"].startswith("rejected: query budget"):  # never executed
                continue
            result = run_query(snapshot, q["sql"], q["params"], *LIMITS)
            if "error" in result:
                continue
            ids = set(row_ids_in(result, known))
            loose |= ids
            retrieved |= ids & set(shadow.table_row_ids(q["sql"], q["params"], *LIMITS))
    finally:
        shadow.close()
    failing = sorted(cited - retrieved - provided)
    return out | {"status": "fail" if failing else "pass", "retrieved_by_agent": sorted(cited & retrieved),
                  "failing": failing, "failing_under_old_rule": sorted(cited - loose - provided)}


def demo_records(path):
    data = json.loads(Path(path).read_text())
    if isinstance(data, dict):  # before_skill.json: {ledger_id: {"answer", ...}}, no SQL saved
        return [{"ledger_id": k, **v} for k, v in data.items()]
    return data


def check_demo(path):
    """Demo recordings: snapshots are rebuilt from data/demo/*.csv exactly as the run built them."""
    ledger = read_rows(config.LEDGER_CSV, LEDGER_COLUMNS)
    bank = read_rows(config.BANK_CSV, BANK_COLUMNS)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for r in demo_records(path):
            target = next(t for t in ledger if t["id"] == r["ledger_id"])
            snap = Path(tmp) / f"{target['id']}.sqlite"
            build_snapshot(target, ledger, bank, snap, config.WINDOW_DAYS)
            rows.append({"id": r["ledger_id"], **check(r, str(snap), target)})
    return rows


def check_stage_d(records):
    rows = []
    for r in records:
        target, _ = snapshot_rows(r["snapshot"])
        rows.append({"id": r["key"], **check(r, r["snapshot"], target)})
    return rows


def summarize(rows):
    return {"answers": len(rows), **{s: sum(r["status"] == s for r in rows) for s in ("pass", "fail", "unverifiable")},
            "citing_rows_provided_by_python": sum(bool(r["provided_by_python"]) for r in rows),
            "unverifiable_cited_rows": sum(len(r.get("needs_agent_retrieval", [])) for r in rows),
            "failing": [r for r in rows if r["status"] == "fail"],
            "failing_under_old_rule": [r["id"] for r in rows if r.get("failing_under_old_rule")]}
