"""Resolution policy table learned from TRAIN (DECISIONS.md D22). Built by data/learn_policy.py.

Resolution is a lookup on the exception type, so Python does it; the model never chooses it.
"""

import json
from pathlib import Path

POLICY_PATH = Path(__file__).with_name("resolution_policy.json")


def load_policy(path=POLICY_PATH):
    """{type: resolution or "judgment"}; MATCH is keyed as "MATCH"."""
    table = json.loads(Path(path).read_text())["table"]
    return {t: e["resolution"] for t, e in table.items()}


def policy_resolution(policy, verdict, exception_type):
    """The resolution for this answer, or None when the table has no fixed entry for it."""
    key = "MATCH" if verdict == "MATCH" else exception_type
    resolution = policy.get(key) if key else None
    return None if resolution in (None, "judgment") else resolution
