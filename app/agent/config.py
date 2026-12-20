"""Model roles, prices, budgets, and paths (DECISIONS.md D11-D13). No secrets here."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelConfig:
    model: str
    reasoning_effort: str
    # USD per 1M tokens, Standard tier, short context (checked 2026-12-19, D11)
    price_input: float
    price_cached_input: float
    price_output: float

    def settings(self):
        """The fixed request settings, recorded in every log line for repeatability."""
        return asdict(self)


MODELS = {
    "gpt-6.2-sol": ModelConfig("gpt-6.2-sol", "medium", 2.00, 0.10, 10.00),
    "gpt-6.1-terra": ModelConfig("gpt-6.1-terra", "medium", 1.00, 0.05, 5.00),
    "gpt-6.3-astra": ModelConfig("gpt-6.3-astra", "medium", 8.00, 0.40, 40.00),
    "gpt-5.6-terra": ModelConfig("gpt-5.6-terra", "low", 2.00, 0.20, 12.00),
}

ROLES = {
    "investigator": "gpt-6.2-sol",       # Stage A
    "skill_writer": "gpt-6.3-astra",     # Stage C
    "explanation_judge": "gpt-5.6-terra",  # Stage D
}

# Query budgets per item (D12)
BUDGET = {"Verified": 2, "Unverified": 8}

# Python routing score (app/agent/score.py) below the threshold -> escalate. The model's own
# confidence no longer routes anything (D28: it was 0.99 for right and wrong alike).
#   d33 (default): field features + process checks, three fitted numbers and the 95% cut-off, both
#        from the saved TRAIN runs (app/agent/routing_score.json, written by python -m app.stage_d routing)
#   d29 (fallback, ROUTING_SCORE=d29): the plain average of four process checks, cut-off 0.8438
ROUTING_PATH = Path(__file__).with_name("routing_score.json")
D29_ROUTING = {"version": "d29", "weights": None, "threshold": 0.8438}


def load_routing(version):
    if version == "d29" or not ROUTING_PATH.exists():  # no fitted file yet -> the old score
        return D29_ROUTING
    saved = json.loads(ROUTING_PATH.read_text())
    return {"version": "d33", "weights": saved["weights"], "threshold": saved["threshold"]}


ROUTING = load_routing(os.environ.get("ROUTING_SCORE", "d33"))
ESCALATION_THRESHOLD = ROUTING["threshold"]

# Snapshot and sandbox limits (D13)
WINDOW_DAYS = 30
MAX_ROWS = 200
QUERY_SECONDS = 2.0

# Inputs and outputs
LEDGER_CSV = "data/demo/ledger.csv"
BANK_CSV = "data/demo/bank.csv"
BOT_RESULTS = "output/bot_results.json"
SNAPSHOT_DIR = "output/snapshots"
RESULTS_PATH = "output/agent_results.json"
TRACE_PATH = "output/agent_trace.jsonl"
