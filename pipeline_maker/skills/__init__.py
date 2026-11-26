"""Skill registry. A skill is one Python function that Claude can call as a tool.

Each workflow owns three skills. In live mode Claude decides which to call, in what order and with which
arguments; without a key the workflow's default plan calls them in order with rules-based logic.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Skill:
    name: str
    workflow: str
    title: str
    description: str
    params: dict
    fn: Callable
    uses_llm: bool = False

    def tool(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.params}


SKILLS: dict[str, Skill] = {}


def skill(workflow: str, title: str, description: str, params: dict | None = None, uses_llm: bool = False):
    """Register a function as a skill. `params` maps argument name to a JSON-schema fragment."""
    def wrap(fn: Callable) -> Callable:
        props = params or {}
        sig = inspect.signature(fn)
        required = [n for n, p in sig.parameters.items()
                    if n != "ctx" and p.default is inspect.Parameter.empty and n in props]
        SKILLS[fn.__name__] = Skill(fn.__name__, workflow, title, description,
                                    {"type": "object", "properties": props, "required": required}, fn, uses_llm)
        return fn
    return wrap


@dataclass
class Context:
    """What a skill gets: the store, settings, Claude, and somewhere to note what happened."""
    store: Any
    settings: Any
    llm: Any
    run_id: int | None = None
    notes: list = field(default_factory=list)
    mode_used: set = field(default_factory=set)

    def note(self, text: str) -> None:
        self.notes.append(text)

    def ask(self, prompt: str, system: str = "", tier: str = "fast", as_json: bool = False, max_tokens: int = 1500):
        """Call Claude if a key is set. Returns None otherwise, so the caller falls back to rules."""
        out = (self.llm.json(prompt, system, tier, max_tokens) if as_json
               else self.llm.text(prompt, system, tier, max_tokens))
        self.mode_used.add("claude" if out is not None else "rules")
        return out


def load_all() -> dict[str, Skill]:
    from . import signals, data, outreach, pipeline  # noqa: F401  (imports register the skills)
    return SKILLS
