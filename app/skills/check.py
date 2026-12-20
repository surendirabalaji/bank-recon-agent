"""Test a draft skill on held-out TRAIN cases, in Python and in the same SQL sandbox (D16).

Positive case (e.g. DUPLICATE): passes if the skill applies and points to that exception type.
Counterexample: passes if the skill does not point to an exception type (references look normal).
Any SQL error, unknown signal, or hard-coded literal is a failure.
"""

import re

from app.agent.sandbox import run_query
from app.agent.snapshot import BANK_COLUMNS, LEDGER_COLUMNS, build_snapshot, read_rows

# One SQL string literal ('' is an escaped quote inside it).
STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
# A literal that looks like a value copied from the examples: a row id, or 3+ digits in a row
# (reference numbers, amounts, dates). Patterns such as '[0-9]' or '+0 days' are allowed.
EXAMPLE_VALUE = re.compile(r"\d{3,}|\b[LB]-\d")
# Words that make a no-type signal sound like "no exception here" (the D28 failure: the agent read
# "normal settlement" as MATCH and stopped checking other fields).
IMPLIES_MATCH = re.compile(r"\b(normal|match(es|ed)?|no exception|clean|settled correctly)\b", re.IGNORECASE)


def static_errors(skill):
    errors = []
    for name in ("applicability_sql", "sql"):
        for lit in STRING_LITERAL.findall(getattr(skill, name)):
            if EXAMPLE_VALUE.search(lit):
                errors.append(f"{name} hard-codes the literal {lit}")
    for i in skill.interpretations:  # D29: a signal with no type must not read as "this is a match"
        if i.suggested_exception_type is None and IMPLIES_MATCH.search(i.meaning):
            errors.append(f"signal {i.signal} suggests no type but its meaning implies a match: "
                          f"{IMPLIES_MATCH.search(i.meaning).group(0)!r}")
    signals = [i.signal for i in skill.interpretations]
    if len(signals) != len(set(signals)):
        errors.append("two interpretations share a signal")
    return errors


def apply_skill(skill, case_dir, snapshot_path):
    """Run the skill on one case. Returns (suggested exception type or None, detail, error)."""
    ledger = read_rows(f"{case_dir}/ledger.csv", LEDGER_COLUMNS)
    bank = read_rows(f"{case_dir}/bank.csv", BANK_COLUMNS)
    target = ledger[0]
    build_snapshot(target, ledger, bank, snapshot_path, 30)

    gate = run_query(snapshot_path, skill.applicability_sql,
                     [target[f] for f in skill.applicability_params], 200, 2.0)
    if "error" in gate:
        return None, "", f"applicability_sql: {gate['error']}"
    if "applies" not in gate["columns"] or not gate["rows"]:
        return None, "", "applicability_sql must return a row with column `applies`"
    if not gate["rows"][0][gate["columns"].index("applies")]:
        return None, "does not apply", None

    result = run_query(snapshot_path, skill.sql, [target[f] for f in skill.sql_params], 200, 2.0)
    if "error" in result:
        return None, "", f"sql: {result['error']}"
    if "signal" not in result["columns"]:
        return None, "", "sql must return a `signal` column"
    meanings = {i.signal: i.suggested_exception_type for i in skill.interpretations}
    signals = [row[result["columns"].index("signal")] for row in result["rows"]]
    unknown = [s for s in signals if s not in meanings]
    if unknown:
        return None, "", f"sql returned signals without an interpretation: {unknown}"
    suggested = sorted({meanings[s] for s in signals if meanings[s]})
    return (suggested[0] if len(suggested) == 1 else (None if not suggested else "AMBIGUOUS"),
            ",".join(map(str, signals)) or "no bank rows", None)


def evaluate_skill(skill, positives, counterexamples, positive_type, work_dir):
    """Run the skill on all held-out cases and return pass rates and failures."""
    report = {"static_errors": static_errors(skill), "positive": [], "counterexample": []}
    for kind, cases in (("positive", positives), ("counterexample", counterexamples)):
        for case in cases:
            suggested, detail, error = apply_skill(skill, case["dir"], f"{work_dir}/{case['task_id']}.sqlite")
            passed = error is None and (suggested == positive_type if kind == "positive"
                                        else suggested is None)
            report[kind].append({"task_id": case["task_id"], "expected": case["expected"],
                                 "suggested": suggested, "signals": detail, "error": error,
                                 "passed": passed})
    for kind in ("positive", "counterexample"):
        rows = report[kind]
        report[f"{kind}_pass_rate"] = round(sum(r["passed"] for r in rows) / len(rows), 3) if rows else None
    report["passed"] = (not report["static_errors"] and report["positive_pass_rate"] == 1.0
                        and report["counterexample_pass_rate"] == 1.0)
    return report
