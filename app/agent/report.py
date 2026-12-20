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
    head = ("| Ledger | RPA | Expected | Predicted | Exp. resolution | Pred. resolution "
            "| Exp. bank | Pred. bank | Conf. | Mismatch |")
    lines = [head, "|" + "---|" * 10]
    for r in results:
        k, a = keys[r["ledger_id"]], r["answer"]
        exp = k["verdict"] + (f" {k['exception_type']}" if k["exception_type"] else "")
        pred = a["verdict"] + (f" {a['exception_type']}" if a["exception_type"] else "")
        diffs = compare(r, k)
        lines.append(f"| {r['ledger_id']} | {r['rpa_status']} | {exp} | {pred} | {k['resolution']} "
                     f"| {a['resolution']} | {k['expected_bank_ids'] or '-'} "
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratchpad", nargs="*", default=[])
    args = parser.parse_args()

    results = json.loads(Path(config.RESULTS_PATH).read_text())
    with open(ANSWER_KEY, newline="") as f:
        keys = {k["ledger_id"]: k for k in csv.DictReader(f)}

    print(table(results, keys))
    right = sum(r["answer"]["verdict"] == keys[r["ledger_id"]]["verdict"] for r in results)
    exact = sum(not compare(r, keys[r["ledger_id"]]) for r in results)
    calls = [c for r in results for c in r["calls"]]
    print(f"\nVerdict right: {right}/{len(results)}. All fields right: {exact}/{len(results)}. "
          f"Model calls: {len(calls)}. Est. cost: ${sum(c['cost_usd'] for c in calls):.4f}. "
          f"Escalated: {sum(r['answer']['resolution'] == 'escalate' for r in results)}.")
    for ledger_id in args.scratchpad:
        print("\n" + scratchpad(next(r for r in results if r["ledger_id"] == ledger_id)))


if __name__ == "__main__":
    main()
