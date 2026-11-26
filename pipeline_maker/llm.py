"""Claude access: plain text, JSON, and a tool-use agent loop. Every call's tokens and cost go to a Usage tracker.

With no ANTHROPIC_API_KEY every method returns None and callers use their rules-based fallback, so the
whole system still runs (and says which mode each step ran in).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Settings


@dataclass
class Usage:
    prices: dict
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    calls: int = 0
    by_model: dict = field(default_factory=dict)

    def add(self, model: str, usage: Any) -> None:
        i = getattr(usage, "input_tokens", 0) or 0
        o = getattr(usage, "output_tokens", 0) or 0
        pin, pout = self.prices.get(model, (3.0, 15.0))
        c = i / 1e6 * pin + o / 1e6 * pout
        self.tokens_in += i
        self.tokens_out += o
        self.cost += c
        self.calls += 1
        m = self.by_model.setdefault(model, {"in": 0, "out": 0, "cost": 0.0})
        m["in"] += i; m["out"] += o; m["cost"] += c


def _text(content) -> str:
    return "".join(getattr(b, "text", "") for b in content if getattr(b, "type", "") == "text").strip()


def parse_json(text: str):
    """Pull the first JSON object or array out of a model reply."""
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    pairs = [("{", "}"), ("[", "]")]
    pairs.sort(key=lambda p: text.find(p[0]) if p[0] in text else len(text))  # outermost bracket first
    for opener, closer in pairs:
        a, b = text.find(opener), text.rfind(closer)
        if a != -1 and b > a:
            try:
                return json.loads(text[a:b + 1])
            except ValueError:
                continue
    return None


class LLM:
    def __init__(self, settings: Settings, client: Any = None):
        self.settings = settings
        self.usage = Usage(settings.prices)
        self.client = client
        if self.client is None and settings.live_llm:
            import anthropic
            self.client = anthropic.Anthropic(api_key=settings.api_key)

    @property
    def live(self) -> bool:
        return self.client is not None

    def model(self, tier: str) -> str:
        return self.settings.fast_model if tier == "fast" else self.settings.smart_model

    def text(self, prompt: str, system: str = "", tier: str = "smart", max_tokens: int = 1200) -> str | None:
        if not self.live:
            return None
        model = self.model(tier)
        kwargs = {"system": system} if system else {}
        r = self.client.messages.create(model=model, max_tokens=max_tokens,
                                        messages=[{"role": "user", "content": prompt}], **kwargs)
        self.usage.add(model, r.usage)
        return _text(r.content)

    def json(self, prompt: str, system: str = "", tier: str = "fast", max_tokens: int = 1500):
        out = self.text(prompt + "\n\nReply with JSON only, no prose.", system, tier, max_tokens)
        return parse_json(out) if out is not None else None

    def agent(self, system: str, task: str, tools: list[dict], execute: Callable[[str, dict], Any],
              tier: str = "smart", max_turns: int = 10, web_search: bool = False,
              on_text: Callable[[str], None] | None = None) -> str | None:
        """Run Claude with tools until it stops asking for them. `execute(name, args)` runs one skill."""
        if not self.live:
            return None
        model = self.model(tier)
        tool_defs = list(tools)
        if web_search:
            tool_defs.append({"type": self.settings.web_search_tool, "name": "web_search", "max_uses": 5})
        messages: list[dict] = [{"role": "user", "content": task}]
        for _ in range(max_turns):
            r = self.client.messages.create(model=model, max_tokens=2500, system=system, tools=tool_defs,
                                            messages=messages)
            self.usage.add(model, r.usage)
            messages.append({"role": "assistant", "content": r.content})
            said = _text(r.content)
            if said and on_text:
                on_text(said)
            calls = [b for b in r.content if getattr(b, "type", "") == "tool_use"]
            if r.stop_reason != "tool_use" or not calls:
                return said
            results = []
            for b in calls:
                try:
                    out = execute(b.name, dict(b.input or {}))
                    payload, err = json.dumps(out, default=str)[:12000], False
                except Exception as e:  # the model sees the error and can recover
                    payload, err = f"Error: {e}", True
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": payload, "is_error": err})
            messages.append({"role": "user", "content": results})
        return "Stopped after the maximum number of steps."
