"""Provider interface (D11). The loop only talks to `Provider.respond`; tests use a fake one."""

import json
import time
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Reply:
    output_items: list          # raw output items, appended to the conversation as-is
    tool_calls: list            # [{"call_id", "name", "arguments"(dict)}]
    text: str | None            # final text answer, if any
    usage: dict = field(default_factory=dict)  # input/cached/output/reasoning tokens
    latency_s: float = 0.0


class Provider(Protocol):
    config: object

    def respond(self, *, instructions, input_items, tools, text_format, tool_choice) -> Reply: ...


def estimate_cost(config, usage):
    """USD estimate from token counts and the Standard-tier prices in config (D11)."""
    cached = usage.get("cached_input_tokens", 0)
    fresh = usage.get("input_tokens", 0) - cached
    out = usage.get("output_tokens", 0)
    return (fresh * config.price_input + cached * config.price_cached_input
            + out * config.price_output) / 1_000_000


class OpenAIProvider:
    """OpenAI Responses API. The client reads OPENAI_API_KEY from the environment."""

    def __init__(self, config):
        from openai import OpenAI  # imported here so tests don't need the package configured

        self.config = config
        self.client = OpenAI()

    def respond(self, *, instructions, input_items, tools, text_format, tool_choice):
        start = time.monotonic()
        tool_args = ({"tools": tools, "tool_choice": tool_choice, "parallel_tool_calls": False}
                     if tools else {})  # the skill writer calls without tools
        response = self.client.responses.create(
            model=self.config.model,
            instructions=instructions,
            input=input_items,
            text={"format": text_format},
            reasoning={"effort": self.config.reasoning_effort},
            store=False,  # nothing kept server-side; reasoning is passed back encrypted instead
            include=["reasoning.encrypted_content"],
            **tool_args,
        )
        latency = time.monotonic() - start
        items = [item.model_dump(mode="json", exclude_none=True) for item in response.output]
        calls = [
            {"call_id": i["call_id"], "name": i["name"], "arguments": json.loads(i["arguments"])}
            for i in items if i["type"] == "function_call"
        ]
        u = response.usage
        usage = {
            "input_tokens": u.input_tokens,
            "cached_input_tokens": u.input_tokens_details.cached_tokens,
            "output_tokens": u.output_tokens,
            "reasoning_tokens": u.output_tokens_details.reasoning_tokens,
        }
        return Reply(items, calls, response.output_text or None, usage, latency)
