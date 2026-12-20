"""Stage A report: compare saved predictions to the answer key (separate step, D15).

    python -m app.agent.report [--scratchpad L-004 L-010]

This is the only agent module that reads answer_key.csv, and it runs after the predictions are saved.
"""

import argparse
import csv
import json
from pathlib import Path

from app.agent import config

ANSWER_KEY = "data/demo/answer_key.csv"


def compare(result, key):
    """List what differs between a prediction and the answer key."""
    a = result["answer"]
    diffs = []
    if a["verdict"] != key["verdict"]:
        diffs.append("verdict")
    if (a["exception_type"] or "") != key["exception_type"]:
        diffs.append("type")
    if a["resolution"] != key["resolution"]:
        diffs.append("resolution")
    expected_ids = sorted(filter(None, key["expected_bank_ids"].split(";")))
    if sorted(a["matched_bank_ids"]) != expected_ids:
        diffs.append("bank ids")
    return diffs


def table(results, keys):
    head = ("| Ledger | RPA | Expected | Predicted | Exp. resolution | Proposed | Final "
            "| Escalation reason | Exp. bank | Pred. bank | Conf. | Mismatch (final) |")
    lines = [head, "|" + "---|" * 12]
    for r in results:
        k, a = keys[r["ledger_id"]], r["answer"]
        exp = k["verdict"] + (f" {k['exception_type']}" if k["exception_type"] else "")
        pred = a["verdict"] + (f" {a['exception_type']}" if a["exception_type"] else "")
        diffs = compare(r, k)
        lines.append(f"| {r['ledger_id']} | {r['rpa_status']} | {exp} | {pred} | {k['resolution']} "
                     f"| {a.get('proposed_resolution') or '-'} | {a['resolution']} "
                     f"| {a.get('escalation_reason') or '-'} | {k['expected_bank_ids'] or '-'} "
                     f"| {';'.join(a['matched_bank_ids']) or '-'} | {a['confidence']:.2f} "
                     f"| {', '.join(diffs) or 'none'} |")
    return "\n".join(lines)


def scratchpad(r):
    a = r["answer"]
    out = [f"### {r['ledger_id']} (RPA: {r['rpa_status']}, queries {r['queries_used']}/{r['budget']})"]
    for s in r["scratchpad"]:
        out += [f"{s['step']}. Hypothesis: {s['hypothesis']}", f"   SQL: {s['sql']}",
                f"   Params: {s['params']}", f"   Returned: {s['returned_row_ids']}",
                f"   Outcome: {s['outcome']}"]
    out.append(f"Answer: {json.dumps(a, indent=2)}")
    out.append(f"Amount checks: {json.dumps(r['amount_checks'], indent=2)}")
    if r["validation_notes"]:
        out.append(f"Validation notes: {json.dumps(r['validation_notes'], indent=2)}")
    return "\n".join(out)


COMPARED = ["verdict", "exception_type", "proposed_resolution", "resolution", "matched_bank_ids",
            "escalation_reason"]


def short(a):
    """One run's answer for one item, as a compact string."""
    text = a["verdict"] + (f" {a['exception_type']}" if a["exception_type"] else "")
    text += f", {a.get('proposed_resolution') or '-'}"
    if a.get("escalation_reason"):
        text += f" -> escalate ({a['escalation_reason']})"
    return text + f", [{';'.join(a['matched_bank_ids']) or '-'}], {a['confidence']:.2f}"


def compare_runs(paths, keys):
    """How often does each item's answer change across repeated runs of the same settings?"""
    runs = [{r["ledger_id"]: r for r in json.loads(Path(p).read_text())} for p in paths]
    ids = sorted(runs[0])
    lines = ["| Ledger | Expected | " + " | ".join(f"Run {n}" for n in range(1, len(runs) + 1))
             + " | Changed fields | Retries |", "|" + "---|" * (len(runs) + 4)]
    changed_items = 0
    field_changes = {f: 0 for f in COMPARED}
    for i in ids:
        answers = [run[i]["answer"] for run in runs]
        changed = [f for f in COMPARED if len({json.dumps(a.get(f)) for a in answers}) > 1]
        changed_items += bool(changed)
        for f in changed:
            field_changes[f] += 1
        k = keys[i]
        exp = k["verdict"] + (f" {k['exception_type']}" if k["exception_type"] else "") + f", {k['resolution']}"
        retries = "/".join(str(len(run[i]["validation_notes"])) for run in runs)
        lines.append(f"| {i} | {exp} | " + " | ".join(short(a) for a in answers)
                     + f" | {', '.join(changed) or 'stable'} | {retries} |")
    print("\n".join(lines))
    print(f"\nItems whose answer changed in any field: {changed_items}/{len(ids)}")
    print("Items changed per field: " + ", ".join(f"{f} {n}" for f, n in field_changes.items()))
    for n, run in enumerate(runs, start=1):
        rs = list(run.values())
        calls = [c for r in rs for c in r["calls"]]
        print(f"Run {n}: verdict right {sum(r['answer']['verdict'] == keys[r['ledger_id']]['verdict'] for r in rs)}"
              f"/{len(rs)}, all fields right {sum(not compare(r, keys[r['ledger_id']]) for r in rs)}/{len(rs)}, "
              f"escalated {sum(r['answer']['resolution'] == 'escalate' for r in rs)}, "
              f"retries {sum(bool(r['validation_notes']) for r in rs)}, "
              f"${sum(c['cost_usd'] for c in calls):.4f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratchpad", nargs="*", default=[])
    parser.add_argument("--compare", nargs="+", metavar="RESULTS_JSON",
                        help="compare repeated runs instead of printing one run")
    args = parser.parse_args()

    with open(ANSWER_KEY, newline="") as f:
        keys = {k["ledger_id"]: k for k in csv.DictReader(f)}
    if args.compare:
        compare_runs(args.compare, keys)
        return
    results = json.loads(Path(config.RESULTS_PATH).read_text())

    print(table(results, keys))
    right = sum(r["answer"]["verdict"] == keys[r["ledger_id"]]["verdict"] for r in results)
    exact = sum(not compare(r, keys[r["ledger_id"]]) for r in results)
    proposed_ok = sum(r["answer"].get("proposed_resolution") == keys[r["ledger_id"]]["resolution"]
                      for r in results)
    print(f"\nProposed resolution right (before routing): {proposed_ok}/{len(results)}.", end="")
    calls = [c for r in results for c in r["calls"]]
    print(f"\nVerdict right: {right}/{len(results)}. All fields right: {exact}/{len(results)}. "
          f"Model calls: {len(calls)}. Est. cost: ${sum(c['cost_usd'] for c in calls):.4f}. "
          f"Escalated: {sum(r['answer']['resolution'] == 'escalate' for r in results)}.")
    for ledger_id in args.scratchpad:
        print("\n" + scratchpad(next(r for r in results if r["ledger_id"] == ledger_id)))


if __name__ == "__main__":
    main()
