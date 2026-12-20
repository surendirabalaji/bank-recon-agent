"""The investigation loop for one ledger item (DECISIONS.md D12).

query -> inspect -> query ... until the model answers or the budget runs out; then validate in
Python; one retry with tools off; otherwise a Python-made escalation.
"""

import json

from pydantic import ValidationError

from app.agent import config
from app.agent.prompts import INSTRUCTIONS, case_message
from app.agent.skills import conflicts, evidence_text, run_skill
from app.agent.provider import estimate_cost
from app.agent.sandbox import ShadowSnapshot, run_query
from app.agent.policy import load_policy
from app.agent.score import routing_score
from app.agent.schema import MODEL_FIELDS, QUERY_TOOL, Answer, answer_format
from app.agent.validate import route, validate


def row_ids_in(result, known_ids):
    """Snapshot row ids that appear anywhere in a query result (as a table row or as a literal)."""
    return sorted({v for row in result.get("rows", []) for v in row if v in known_ids})


def provenance(answer, retrieved_ids, provided_ids, checks=()):
    """Each cited row -> "retrieved by agent" (a query returned it as a table row) or
    "provided by Python" (the target row, or a row in approved-skill evidence) (D35)."""
    cited = set(answer["evidence_row_ids"]) | set(answer["matched_bank_ids"])
    cited |= {op["row_id"] for c in checks for op in c["operands"]}
    return {r: "retrieved by agent" if r in retrieved_ids else
            "provided by Python" if r in provided_ids else "not shown" for r in sorted(cited)}


def escalation(missing):
    """The safe fallback answer when no valid answer can be produced (Python-made, D20)."""
    return {"verdict": "EXCEPTION", "exception_type": None, "resolution": "escalate",
            "matched_bank_ids": [], "confidence": 0.0,
            "reason": "No valid, evidence-backed answer; sent to a human.",
            "evidence_row_ids": [], "missing_evidence": [{"item": m, "blocking": True} for m in missing],
            "proposed_resolution": None, "escalation_reason": "validation_failed"}


class Investigation:
    def __init__(self, provider, target, rpa_status, snapshot_path, tables, budget, limits,
                 threshold=None, policy=None, skills=()):
        self.provider = provider
        self.threshold = threshold  # routing-score cutoff (D29); None = not applied
        self.policy = policy if policy is not None else load_policy()  # type -> resolution (D22)
        self.target = target
        self.snapshot_path = snapshot_path
        self.tables = tables
        self.budget = budget
        self.limits = limits  # {"max_rows": ..., "seconds": ...}
        self.known_ids = {r["id"] for rows in tables.values() for r in rows}
        # D35: a row is citable if a query returned it as a table row (retrieved by the agent) or if
        # Python showed it (the target row, approved-skill evidence). Kept apart for the audit.
        self.retrieved_ids = set()
        self.provided_ids = {target["id"]}
        self.shadow = ShadowSnapshot(snapshot_path)
        self.queries_used = 0
        self.scratchpad = []
        self.calls = []
        # Python runs applicable approved skills itself (D26): evidence, not part of the query budget.
        self.skills = [f"{s['name']} v{s['version']}" for s in skills]  # recorded for the audit
        self.skill_evidence = [run_skill(s, target, snapshot_path) for s in skills]
        self.provided_ids |= {r["bank_id"] for ev in self.skill_evidence for r in ev["rows"]} & self.known_ids
        texts = [evidence_text(ev) for ev in self.skill_evidence]
        self.items = [{"role": "user", "content": case_message(target, rpa_status, budget, texts)}]

    def ask(self, tools_on):
        reply = self.provider.respond(
            instructions=INSTRUCTIONS, input_items=self.items, tools=[QUERY_TOOL],
            text_format=answer_format(), tool_choice="auto" if tools_on else "none")
        self.items += reply.output_items
        self.calls.append({"model": self.provider.config.model,
                           "settings": self.provider.config.settings(),
                           "usage": reply.usage, "latency_s": round(reply.latency_s, 3),
                           "cost_usd": round(estimate_cost(self.provider.config, reply.usage), 6)})
        return reply

    def run_tool(self, call):
        args = call["arguments"]
        if self.queries_used >= self.budget:  # not counted: the budget is already spent
            result = {"error": "rejected: query budget exhausted"}
        elif call["name"] != "query_case":
            self.queries_used += 1
            result = {"error": f"rejected: unknown tool {call['name']}"}
        else:
            self.queries_used += 1
            result = run_query(self.snapshot_path, args["sql"], args["params"],
                               self.limits["max_rows"], self.limits["seconds"])
        ids = [] if "error" in result else sorted(
            set(row_ids_in(result, self.known_ids)) &
            set(self.shadow.table_row_ids(args["sql"], args["params"], self.limits["max_rows"], self.limits["seconds"])))
        self.retrieved_ids.update(ids)
        left = self.budget - self.queries_used
        outcome = result["error"] if "error" in result else (
            f"{result['row_count']} rows" + (" (truncated)" if result["truncated"] else ""))
        self.scratchpad.append({"step": self.queries_used, "hypothesis": args.get("hypothesis", ""),
                                "sql": args.get("sql", ""), "params": args.get("params", []),
                                "returned_row_ids": ids, "outcome": outcome})
        self.items.append({"type": "function_call_output", "call_id": call["call_id"],
                           "output": json.dumps({**result, "queries_left": left})})

    def check(self, reply):
        """Parse and validate a final reply. Returns (answer dict or None, errors)."""
        if reply.tool_calls:
            return None, ["tool call made while tools were off"]
        try:
            answer = Answer.model_validate_json(reply.text or "")
        except ValidationError as e:
            return None, [f"schema: {err['loc']}: {err['msg']}" for err in e.errors()]
        checks, reason, errors = validate(answer, self.tables, self.retrieved_ids | self.provided_ids,
                                          self.target["id"])
        if errors:
            return None, errors
        public = {k: v for k, v in answer.model_dump().items() if k in MODEL_FIELDS} | {"reason": reason}
        found = conflicts(public, self.skill_evidence)
        public = route(public, self.policy, found)
        return {"answer": public, "amount_checks": checks, "raw_reason": answer.reason,
                "skill_conflicts": found}, []

    def run(self):
        reply = self.ask(tools_on=True)
        for _ in range(self.budget + 2):  # hard stop even if the model keeps calling tools
            if not reply.tool_calls:
                break
            for call in reply.tool_calls:
                self.run_tool(call)
            reply = self.ask(tools_on=self.queries_used < self.budget)

        result, errors = self.check(reply)
        notes = []
        if errors:  # one retry, tools off
            for call in reply.tool_calls:  # every function call needs an output before the next turn
                self.items.append({"type": "function_call_output", "call_id": call["call_id"],
                                   "output": json.dumps({"error": "rejected: tools are off"})})
            notes.append({"attempt": 1, "errors": errors})
            self.items.append({"role": "user", "content":
                               "Your answer was rejected:\n- " + "\n- ".join(errors) +
                               "\nFix it using only rows you already saw. No more queries."})
            result, errors = self.check(self.ask(tools_on=False))
            if errors:
                notes.append({"attempt": 2, "errors": errors})
                result = {"answer": escalation(["a valid answer: " + e for e in errors]),
                          "amount_checks": [], "raw_reason": None, "skill_conflicts": []}

        # D29/D34: Python's routing score, not the model's confidence, decides below_threshold.
        scored = routing_score(result["answer"], len(notes), result["skill_conflicts"], self.queries_used,
                               self.target, self.tables["bank"])
        answer = result["answer"] | {"score": scored["score"]}
        if self.threshold is not None and answer["escalation_reason"] is None and answer["score"] < self.threshold:
            answer |= {"resolution": "escalate", "escalation_reason": "below_threshold"}
        result = result | {"answer": answer, "score_parts": scored["parts"], "score_fields": scored["fields"],
                           "score_version": config.ROUTING["version"]}

        self.shadow.close()
        cited = provenance(result["answer"], self.retrieved_ids, self.provided_ids, result["amount_checks"])
        return {**result, "validation_notes": notes, "queries_used": self.queries_used, "cited_rows": cited,
                "budget": self.budget, "skills": self.skills, "skill_evidence": self.skill_evidence,
                "scratchpad": self.scratchpad,
                "calls": self.calls}
