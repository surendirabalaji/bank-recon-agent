"""The investigator's answer schema (DECISIONS.md D14) and the strict JSON schemas sent to OpenAI."""

import copy
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ReconEval's 9 types + the 4 hand-made types of D9.
ExceptionType = Literal[
    "AMOUNT_MISMATCH", "FX_CONVERSION_ERROR", "BENEFICIARY_MISMATCH", "COUNTERPARTY_MISMATCH",
    "VALUE_DATE_MISMATCH", "MISSING_MESSAGE", "PARTIAL_MATCH", "DUPLICATE", "FIELD_CORRUPTION",
    "FEE_DEDUCTION", "SPLIT_PAYMENT", "COMBINED_PAYMENT", "FX_FEE",
]
Resolution = Literal["auto-adjust", "flag-review", "reject", "rebook", "escalate"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Operand(Strict):
    row_id: str
    field: Literal["amount", "fx_rate"]
    sign: Literal["+", "-"] = Field(description="Used by signed_sum only; use '+' otherwise.")
    # Field(...) without a default keeps every field required, as strict mode needs.


class AmountCheck(Strict):
    operation: Literal["signed_sum", "multiply", "divide"] = Field(
        description="signed_sum: sum of sign*value. multiply: product. divide: first / second.")
    operands: list[Operand]
    currency: str
    claimed_result: str = Field(description="Plain decimal string, e.g. -6.75")
    description: str


class MissingEvidence(Strict):
    item: str
    blocking: bool = Field(description="True only if, without it, the link between the ledger row and "
                                       "the bank row(s) cannot be established from the snapshot.")


class Answer(Strict):
    verdict: Literal["MATCH", "EXCEPTION"]
    exception_type: ExceptionType | None
    matched_bank_ids: list[str]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(description="Use {check_1}, {check_2}, ... for money figures; never type them.")
    evidence_row_ids: list[str]
    missing_evidence: list[MissingEvidence]
    amount_checks: list[AmountCheck]


# What the model answers (amount_checks are kept separately after validation):
MODEL_FIELDS = ["verdict", "exception_type", "matched_bank_ids", "confidence",
                "reason", "evidence_row_ids", "missing_evidence"]
# Set by Python, not by the model: resolution from the policy table (D22), routing (D20).
ROUTING_FIELDS = ["resolution", "proposed_resolution", "escalation_reason"]
ESCALATION_REASONS = ["validation_failed", "no_policy", "blocking_evidence", "skill_conflict",
                      "below_threshold", "policy"]


def _drop_keys(node, keys):
    """Remove validation-only keywords; Pydantic still enforces them after parsing."""
    if isinstance(node, dict):
        return {k: _drop_keys(v, keys) for k, v in node.items() if k not in keys}
    if isinstance(node, list):
        return [_drop_keys(v, keys) for v in node]
    return node


def answer_format():
    """Structured Outputs format for the final answer (strict)."""
    schema = _drop_keys(copy.deepcopy(Answer.model_json_schema()), {"minimum", "maximum", "default"})
    return {"type": "json_schema", "name": "reconciliation_answer", "schema": schema, "strict": True}


QUERY_TOOL = {
    "type": "function",
    "name": "query_case",
    "description": "Run one read-only SQLite SELECT against this case's snapshot. "
                   "Counts against the query budget, including rejected or timed-out queries.",
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {
            "hypothesis": {"type": "string", "description": "One sentence: what this query tests."},
            "sql": {"type": "string", "description": "A single SELECT or WITH ... SELECT. Use ? placeholders."},
            "params": {
                "type": "array",
                "description": "Values bound to the ? placeholders, in order.",
                "items": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "null"}]},
            },
        },
        "required": ["hypothesis", "sql", "params"],
        "additionalProperties": False,
    },
}
