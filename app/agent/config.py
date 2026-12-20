"""Model roles, prices, budgets, and paths (DECISIONS.md D11-D13). No secrets here."""

from dataclasses import asdict, dataclass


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

# Python routing score (app/agent/score.py) below this -> escalate (D29). Calibrated on the saved
# TRAIN runs: lowest score where >= 95% of kept answers were right (stratified sample, coverage 26%).
# The model's own confidence no longer routes anything (D28: it was 0.99 for right and wrong alike).
ESCALATION_THRESHOLD = 0.8438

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
