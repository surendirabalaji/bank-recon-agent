"""Learn the resolution policy table from the ReconEval TRAIN split (DECISIONS.md D22).

Run from the repo root:  python data/learn_policy.py

Writes app/agent/resolution_policy.json: exception type -> resolution, with n and purity.
A type gets a fixed resolution only with n >= MIN_N and purity >= MIN_PURITY; otherwise it is
marked "judgment" (the agent escalates it). The 4 hand-made D9 types come from the D9 table.
Eval is never read here.
"""

import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

OUT = Path("app/agent/resolution_policy.json")
MIN_N = 30
MIN_PURITY = 0.99

# D9: hand-made scenarios, scored separately; TRAIN has none, so these are set by hand.
D9 = {"FEE_DEDUCTION": "auto-adjust", "SPLIT_PAYMENT": "flag-review",
      "COMBINED_PAYMENT": "flag-review", "FX_FEE": "flag-review"}


def learn(pairs):
    """Return {type: entry} from (exception type or MATCH, resolution) pairs."""
    counts = defaultdict(Counter)
    for exception_type, resolution in pairs:
        counts[exception_type][resolution] += 1
    table = {}
    for t, c in sorted(counts.items()):
        resolution, top = c.most_common(1)[0]
        n = sum(c.values())
        fixed = n >= MIN_N and top / n >= MIN_PURITY
        table[t] = {"resolution": resolution if fixed else "judgment", "n": n,
                    "purity": round(top / n, 4), "counts": dict(c), "source": "ReconEval train"}
    return table


def train_pairs():
    from datasets import load_from_disk  # only needed when reading the raw split

    train = load_from_disk("data/raw/recon-eval")["train"]
    return [(e["exception_type"] or "MATCH", e["resolution"]) for e in train["expected"]]


def main():
    table = learn(train_pairs())
    for t, resolution in D9.items():
        table[t] = {"resolution": resolution, "n": 0, "purity": None, "counts": {}, "source": "D9"}
    policy = {"version": 1, "learned_on": date.today().isoformat(), "split": "train",
              "min_n": MIN_N, "min_purity": MIN_PURITY, "table": table}
    OUT.write_text(json.dumps(policy, indent=2) + "\n")
    for t, e in table.items():
        print(f"{t:22} {e['resolution']:12} n={e['n']:5} purity={e['purity']} ({e['source']})")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
