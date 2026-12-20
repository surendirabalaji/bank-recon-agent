"""Run the investigator on every ledger item (Stage A).

    python -m app.agent.run [--model gpt-6.2-sol] [--limit N] [--only L-004] [--no-skills] [--cap USD]
    python -m app.agent.run --rescore data/saved_run/agent_results.json   # Python routing only, no model

Reads only ledger.csv, bank.csv, and the bot's statuses. Never opens the answer key.
Writes output/agent_results.json (answers + scratchpads) and output/agent_trace.jsonl.
"""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv

from app.agent import config
from app.agent.investigate import Investigation
from app.agent.skills import applicable, load_active
from app.agent.snapshot import BANK_COLUMNS, LEDGER_COLUMNS, build_snapshot, read_rows


def load_statuses(path):
    """ledger_id -> "Verified" | "Unverified" from the bot's results (nothing else is kept)."""
    return {r["ledger_id"]: r["status"] for r in json.loads(Path(path).read_text())}


def investigate_all(provider, ledger_csv, bank_csv, bot_results, snapshot_dir, ids=None,
                    active_skills=(), threshold=config.ESCALATION_THRESHOLD):
    ledger = read_rows(ledger_csv, LEDGER_COLUMNS)
    bank = read_rows(bank_csv, BANK_COLUMNS)
    statuses = load_statuses(bot_results)
    for target in ledger:
        if ids is not None and target["id"] not in ids:
            continue
        status = statuses.get(target["id"], "Unverified")  # no bot result: treat as Unverified
        path = Path(snapshot_dir) / f"{target['id']}.sqlite"
        tables = build_snapshot(target, ledger, bank, path, config.WINDOW_DAYS)
        start = time.monotonic()
        inv = Investigation(provider, target, status, path, tables, config.BUDGET[status],
                            {"max_rows": config.MAX_ROWS, "seconds": config.QUERY_SECONDS},
                            threshold,
                            skills=applicable(active_skills, target, path))
        result = inv.run()
        yield {"ledger_id": target["id"], "rpa_status": status, "snapshot": str(path),
               "latency_s": round(time.monotonic() - start, 3), **result}, inv.items


def rescore(results, ledger_csv, bank_csv, threshold=config.ESCALATION_THRESHOLD):
    """Recompute Python's routing score (config.ROUTING) on saved answers. The model's answers are not
    changed and no model is called; Python's routing (policy, skill conflicts, score threshold) and the
    D35 provenance of cited rows are redone."""
    from app.agent.policy import load_policy
    from app.agent.score import routing_score
    from app.agent.validate import reroute

    policy = load_policy()
    ledger = read_rows(ledger_csv, LEDGER_COLUMNS)
    bank = read_rows(bank_csv, BANK_COLUMNS)
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for r in results:
            target = next(t for t in ledger if t["id"] == r["ledger_id"])
            tables = build_snapshot(target, ledger, bank, Path(tmp) / f"{target['id']}.sqlite", config.WINDOW_DAYS)
            a = reroute(r["answer"], policy, r["skill_conflicts"])  # routing redone, no threshold yet
            s = routing_score(a, len(r["validation_notes"]), r["skill_conflicts"], r["queries_used"],
                              target, tables["bank"])
            a = a | {"score": s["score"]}
            if threshold is not None and a["escalation_reason"] is None and a["score"] < threshold:
                a |= {"resolution": "escalate", "escalation_reason": "below_threshold"}
            out.append(r | {"answer": a, "score_parts": s["parts"], "score_fields": s["fields"],
                            "score_version": config.ROUTING["version"],
                            "cited_rows": cited_rows(r, Path(tmp) / f"{target['id']}.sqlite", target)})
    return out


def cited_rows(record, snapshot, target):
    """D35 provenance of a saved answer's cited rows, by replaying its saved SQL (no model call)."""
    from app.stage_d.citations import check

    c = check(record, str(snapshot), target)
    return {**{i: "retrieved by agent" for i in c.get("retrieved_by_agent", [])},
            **{i: "provided by Python" for i in c["provided_by_python"] if i not in c.get("retrieved_by_agent", [])},
            **{i: "not shown" for i in c.get("failing", [])}}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    load_dotenv()  # AGENT_MODEL (optional) and OPENAI_API_KEY; the key is read by the client, never logged
    default_model = os.environ.get("AGENT_MODEL") or config.ROLES["investigator"]
    parser.add_argument("--model", default=default_model, choices=sorted(config.MODELS),
                        help="default: AGENT_MODEL from .env, else the configured investigator")
    parser.add_argument("--limit", type=int, help="investigate only the first N items")
    parser.add_argument("--only", nargs="*", help="investigate only these ledger ids")
    parser.add_argument("--no-skills", action="store_true", help="ignore active skills (for comparisons)")
    parser.add_argument("--cap", type=float, help="USD limit: stop before an item that could pass it")
    parser.add_argument("--rescore", metavar="RESULTS_JSON",
                        help="recompute the routing score of saved results in place (no model calls)")
    args = parser.parse_args()
    if args.rescore:
        path = Path(args.rescore)
        path.write_text(json.dumps(rescore(json.loads(path.read_text()), config.LEDGER_CSV, config.BANK_CSV), indent=2))
        print(f"Rescored {path} with the {config.ROUTING['version']} score, threshold {config.ESCALATION_THRESHOLD}.")
        return

    if args.model not in config.MODELS:  # a bad AGENT_MODEL in .env bypasses argparse's choices
        raise SystemExit(f"Unknown model {args.model!r}. Choose one of: {', '.join(sorted(config.MODELS))}")
    from app.agent.provider import OpenAIProvider

    provider = OpenAIProvider(config.MODELS[args.model])
    ids = [r["id"] for r in read_rows(config.LEDGER_CSV, ["id"])]
    if args.only:
        ids = [i for i in ids if i in args.only]
    ids = set(ids[: args.limit] if args.limit else ids)

    results = []
    Path(config.TRACE_PATH).parent.mkdir(parents=True, exist_ok=True)
    with open(config.TRACE_PATH, "w") as trace:
        skills = [] if args.no_skills else load_active()
        print(f"Active skills: {[f'{s['name']} v{s['version']}' for s in skills] or 'none'}")
        runs = investigate_all(provider, config.LEDGER_CSV, config.BANK_CSV,
                               config.BOT_RESULTS, config.SNAPSHOT_DIR, ids, skills)
        spent, worst = 0.0, 0.04  # worst = costliest item so far (starts with a safe guess)
        while True:
            if args.cap is not None and spent + 1.5 * worst > args.cap:
                print(f"SPEND CAP ${args.cap:.2f} reached after ${spent:.4f}: "
                      f"stopped early, {len(results)} items done.")
                break
            try:
                result, items = next(runs)
            except StopIteration:
                break
            results.append(result)
            trace.write(json.dumps({"ledger_id": result["ledger_id"], "items": items,
                                    "calls": result["calls"]}) + "\n")
            a = result["answer"]
            cost = sum(c["cost_usd"] for c in result["calls"])
            spent, worst = spent + cost, max(worst, cost)
            print(f"{result['ledger_id']} {result['rpa_status']:<10} {a['verdict']:<9} "
                  f"{a['exception_type'] or '-':<20} {a['resolution']:<11} "
                  f"q={result['queries_used']}/{result['budget']} ${cost:.4f}", flush=True)

    Path(config.RESULTS_PATH).write_text(json.dumps(results, indent=2))
    total = sum(c["cost_usd"] for r in results for c in r["calls"])
    print(f"\n{len(results)} items, est. ${total:.4f}. Wrote {config.RESULTS_PATH}, {config.TRACE_PATH}")


if __name__ == "__main__":
    main()
