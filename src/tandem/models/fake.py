"""Scripted model for tests and CI evals: deterministic and free."""
from __future__ import annotations

import asyncio
import json

from ..db import new_id
from .gateway import Completion, ToolCall, Unavailable


def say(text: str, **kw) -> Completion:
    return Completion(text=text, tokens_in=kw.get("tin", 100), tokens_out=kw.get("tout", 50))


def call(name: str, **args) -> Completion:
    return Completion(tool_calls=[ToolCall(new_id(), name, args)], tokens_in=100, tokens_out=30)


def finish(summary: str = "done") -> Completion:
    return call("finish", summary=summary)


def bad_json() -> Completion:
    return Completion(malformed="tool call 'fs_write' has arguments that are not a JSON object", tokens_in=100)


def offline() -> Exception:
    return Unavailable("offline (fake)")


class FakeClient:
    """`script` items are Completions, Exceptions to raise, or callables(messages, tools) -> Completion.
    When the script runs out, the last item repeats (handy for runaway-loop tests)."""

    def __init__(self, script, delay: float = 0.0):
        self.script = list(script)
        self.delay = delay
        self.calls: list[dict] = []
        self.i = 0

    async def complete(self, model, messages, tools=None, strict=False) -> Completion:
        self.calls.append({"model": model, "messages": json.loads(json.dumps(messages, default=str)),
                           "tools": [t["name"] for t in tools or []], "strict": strict})
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.script:
            raise AssertionError("FakeClient called with an empty script")
        item = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(messages, tools)
        # fresh ids each call so repeated items don't collide
        return Completion(**{**item.__dict__, "tool_calls": [ToolCall(new_id(), c.name, dict(c.args))
                                                              for c in item.tool_calls]})

    async def embed(self, model, texts):
        # bag-of-letters embedding: similar text -> similar vector; good enough for tests
        out = []
        for t in texts:
            v = [0.0] * 4
            for ch in t.lower():
                v[ord(ch) % 4] += 1.0
            n = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([x / n for x in v])
        return out
