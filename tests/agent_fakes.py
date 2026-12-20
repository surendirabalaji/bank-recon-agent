"""A scripted stand-in for the OpenAI provider, so agent tests never call the API."""

import copy
import json

from app.agent.config import MODELS
from app.agent.provider import Reply


def tool_call(n, sql, params=(), hypothesis="test"):
    args = {"hypothesis": hypothesis, "sql": sql, "params": list(params)}
    item = {"type": "function_call", "call_id": f"c{n}", "name": "query_case",
            "arguments": json.dumps(args)}
    return Reply([item], [{"call_id": f"c{n}", "name": "query_case", "arguments": args}], None,
                 {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 10})


def final(answer):
    text = json.dumps(answer)
    return Reply([{"type": "message", "role": "assistant", "content": text}], [], text,
                 {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 50})


def answer(**overrides):
    base = {"verdict": "EXCEPTION", "exception_type": None,
            "matched_bank_ids": [], "confidence": 0.2, "reason": "Not enough evidence.",
            "evidence_row_ids": [], "missing_evidence": [{"item": "statement for this payment",
                                                          "blocking": True}],
            "amount_checks": []}
    return base | overrides


class FakeProvider:
    """Returns scripted replies in order and records everything it was sent."""

    def __init__(self, replies):
        self.config = MODELS["gpt-6.2-sol"]
        self.replies = list(replies)
        self.requests = []

    def respond(self, *, instructions, input_items, tools, text_format, tool_choice):
        self.requests.append(copy.deepcopy({"instructions": instructions, "input": input_items,
                                            "tools": tools, "tool_choice": tool_choice}))
        return self.replies.pop(0)
