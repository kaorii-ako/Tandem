"""One door for every model call: kill check, privacy check, budget check, audit."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .. import audit, killswitch
from . import cost


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Completion:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    malformed: str | None = None  # objective escalation signal
    refusal: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    cache_write: int = 0
    cache_read: int = 0
    cost_usd: float = 0.0
    raw: list | None = None  # provider-native content; Claude thinking blocks must round-trip unchanged


class Unavailable(Exception):
    """Provider can't be reached right now (offline, no key, rate limited). Not the model's fault."""


class PinnedLocal(Exception):
    """Defence in depth: something tried to send a pinned task to Claude."""


class Gateway:
    def __init__(self, cfg, conn, clients: dict | None = None):
        self.cfg, self.conn = cfg, conn
        self.clients = dict(clients or {})

    def client(self, provider: str):
        if provider not in self.clients:
            if provider == "local":
                from .local import LocalClient
                self.clients[provider] = LocalClient(self.cfg.local)
            else:
                from .claude import ClaudeClient
                self.clients[provider] = ClaudeClient(self.cfg.claude)
        return self.clients[provider]

    def claude_unavailable(self, model: str | None = None) -> str | None:
        """Why Claude can't be used right now, or None if it can."""
        c = self.cfg.claude
        model = model or c.worker
        if "claude" not in self.clients:
            from ..system.claude_auth import unavailable
            why = unavailable(self.cfg)
            if why:
                return why
        if not model:
            return "no Claude model configured"
        if model not in c.prices:
            return f"no price configured for {model}, so spend caps can't be enforced"
        return cost.over_daily(self.conn, self.cfg)

    async def complete(self, provider: str, model: str, messages: list[dict], tools: list[dict] | None = None,
                       *, task: dict, run_id: str, strict: bool = False) -> Completion:
        killswitch.check()
        if provider == "claude":
            if task.get("pin_local"):
                raise PinnedLocal(f"task {task['id']} is pinned local")
            cost.check(self.conn, self.cfg, task, model, messages)
        comp = await self.client(provider).complete(model, messages, tools, strict=strict)
        comp.cost_usd = cost.of(self.cfg, provider, model, comp.tokens_in, comp.tokens_out,
                                comp.cache_write, comp.cache_read)
        audit.log(self.conn, f"agent:{run_id}", "model_call", {
            "provider": provider, "model": model, "tokens_in": comp.tokens_in, "tokens_out": comp.tokens_out,
            "cost_usd": round(comp.cost_usd, 6), "tool_calls": [c.name for c in comp.tool_calls],
            "malformed": comp.malformed, "refusal": comp.refusal}, task_id=task["id"], run_id=run_id)
        return comp

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embeddings are always local. None if no embed model or it's unreachable."""
        if not self.cfg.local.embed_model:
            return None
        if "embed" not in self.clients:
            if self.cfg.local.embed_base_url:
                from .local import LocalClient
                self.clients["embed"] = LocalClient(self.cfg.local, base_url=self.cfg.local.embed_base_url)
            else:
                self.clients["embed"] = self.client("local")
        try:
            return await self.clients["embed"].embed(self.cfg.local.embed_model, texts)
        except Exception:  # unreachable, wrong model type, bad dims: fall back to keyword search
            return None
