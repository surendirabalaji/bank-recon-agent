"""Skill writer (D16): drafts one reusable skill from simulated-reviewer corrections.

The writer sees TRAIN corrections (with the correct labels). Its output is a *draft*: a condition,
parameterized read-only SQL over the case snapshot, evidence requirements, and how to read the
SQL's `signal` column. Python then tests it (check.py); only the user can activate it.
"""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.provider import estimate_cost
from app.agent.schema import ExceptionType, _drop_keys
from app.agent.snapshot import LEDGER_COLUMNS

LedgerField = Literal[tuple(LEDGER_COLUMNS)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Interpretation(Strict):
    signal: str = Field(description="A value the SQL can return in its `signal` column.")
    meaning: str
    suggested_exception_type: ExceptionType | None = Field(
        description="What this signal points to; null if it means the references are normal.")


class SkillDraft(Strict):
    title: str
    applies_when: str = Field(description="Plain-language condition, for the investigator and reviewer.")
    applicability_sql: str = Field(description="One SELECT returning one row with column `applies` (1/0).")
    applicability_params: list[LedgerField] = Field(description="Target ledger fields bound to its ? marks.")
    sql: str = Field(description="One SELECT over the bank table returning `bank_id` and `signal`.")
    sql_params: list[LedgerField] = Field(description="Target ledger fields bound to its ? marks, in order.")
    evidence_requirements: list[str]
    interpretations: list[Interpretation]
    rationale: str = Field(description="What pattern in the corrections this captures, without row ids.")


INSTRUCTIONS = """\
You write one reusable investigation skill for a bank reconciliation agent.

The agent investigates one target ledger row at a time in a read-only SQLite snapshot:
- ledger(id, date, counterparty, reference, amount, currency, fx_rate, account)
- bank(id, date, description, amount, currency, account); description = "<statement ref> / <beneficiary> / <bank code>"
- ledger_history(id, date, reference)
All values are TEXT. Allowed: one SELECT (CTEs allowed) and common functions such as instr,
substr, replace, upper, lower, length, trim, abs, round, sum, count, coalesce, iif, like.

You get reviewer records: the agent's answer for a TRAIN case, the reviewer's correct label, and the
case's rows. Some are mistakes, some are confirmations. Find the general rule behind the focus
topic and write a skill that captures it.

Rules:
- Generalize. No row ids, no specific reference numbers, names, or amounts from the examples.
- Values of the target ledger row come in only through parameters (applicability_params, sql_params).
- `sql` must return one row per bank row in the snapshot, with columns bank_id and signal.
- Every value `signal` can take must have exactly one interpretation.
- A signal that means "references look normal" has suggested_exception_type null.
"""


def writer_input(focus, records):
    return [{"role": "user", "content": f"Focus: {focus}\n\nReviewer records (JSON):\n"
             + json.dumps(records, indent=1)}]


def skill_format():
    schema = _drop_keys(SkillDraft.model_json_schema(), {"minimum", "maximum", "default"})
    return {"type": "json_schema", "name": "skill_draft", "schema": schema, "strict": True}


def draft_skill(provider, focus, records):
    """Ask the skill writer for a draft. Returns (SkillDraft, call log)."""
    reply = provider.respond(instructions=INSTRUCTIONS, input_items=writer_input(focus, records),
                             tools=[], text_format=skill_format(), tool_choice="none")
    call = {"model": provider.config.model, "settings": provider.config.settings(),
            "usage": reply.usage, "latency_s": round(reply.latency_s, 3),
            "cost_usd": round(estimate_cost(provider.config, reply.usage), 6)}
    return SkillDraft.model_validate_json(reply.text), call
