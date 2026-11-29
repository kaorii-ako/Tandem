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


class ClaudeNotAllowed(Unavailable):
    """ask_first is on and no human has said yes to Claude for this task."""


from ..tasks import CLAUDE_OK  # task tag a human adds to allow Claude (tasks.allow_claude)


def waiting_for_ok(task: dict) -> str:
    return f"waiting for your OK to use Claude (tandem allow-claude {task['id'][-8:]})"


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

    # ---------- another person's task (public mode): their own model account, never the admin's ----------

    @staticmethod
    def guest(task: dict | None) -> bool:
        return bool(task and task.get("owner_id") and not task.get("owner_admin", True))

    def remote_model(self, task: dict | None, default: str | None) -> str | None:
        """The rung-3 model this task would use: the owner's own account for guests, else the configured one."""
        if self.guest(task):
            from . import accounts
            acc = accounts.get(self.conn, task["owner_id"])
            return acc.model if acc else default
        return default

    def _guest_unavailable(self, task: dict) -> str | None:
        from . import accounts
        acc = accounts.get(self.conn, task["owner_id"])
        if not acc:
            return "no model account yet: add your own Claude or OpenAI-compatible key under Account"
        spent = accounts.spent_today(self.conn, task["owner_id"])
        if spent >= acc.daily_usd:
            return f"your daily cap ${acc.daily_usd:.2f} is reached (spent ${spent:.4f})"
        if not self.claude_allowed(task):
            return f"waiting for your OK to use your {acc.model} account"
        return None

    async def _guest_complete(self, task, run_id, messages, tools, strict) -> Completion:
        from . import accounts
        acc = accounts.get(self.conn, task["owner_id"])
        if not acc:
            raise ClaudeNotAllowed("no model account for this task's owner")
        est_in = len(str(messages)) / 3.5
        est = accounts.cost(acc, int(est_in), min(self.cfg.claude.max_tokens, 2000))
        cap = task.get("budget_usd") or self.cfg.budget.per_task_usd
        spent = cost.spent_task(self.conn, task["id"])
        if spent + est > cap:
            raise cost.BudgetExceeded(f"per-task cap ${cap:.2f} (spent ${spent:.4f}, next call ~${est:.4f})")
        day = accounts.spent_today(self.conn, task["owner_id"])
        if day + est > acc.daily_usd:
            raise cost.BudgetExceeded(f"your daily cap ${acc.daily_usd:.2f} (spent ${day:.4f}, next call ~${est:.4f})")
        key = f"user:{acc.user_id}:{acc.provider}:{acc.base_url}:{acc.key_hint}"
        if key not in self.clients:
            self.clients[key] = accounts.client(self.conn, acc, self.cfg)
        comp = await self.clients[key].complete(acc.model, messages, tools, strict=strict)
        comp.cost_usd = accounts.cost(acc, comp.tokens_in, comp.tokens_out, comp.cache_write, comp.cache_read)
        audit.log(self.conn, f"agent:{run_id}", "model_call", {
            "provider": acc.provider, "account": "own", "model": acc.model, "tokens_in": comp.tokens_in,
            "tokens_out": comp.tokens_out, "cost_usd": round(comp.cost_usd, 6),
            "tool_calls": [c.name for c in comp.tool_calls], "malformed": comp.malformed, "refusal": comp.refusal},
            task_id=task["id"], run_id=run_id)
        return comp

    def claude_unavailable(self, model: str | None = None, task: dict | None = None) -> str | None:
        """Why Claude can't be used right now (for this task, if given), or None if it can."""
        if self.guest(task):
            return self._guest_unavailable(task)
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
        over = cost.over_daily(self.conn, self.cfg)
        if over:
            return over
        if task is not None and not self.claude_allowed(task):
            return waiting_for_ok(task)
        return None

    def claude_allowed(self, task: dict) -> bool:
        return not self.cfg.claude.ask_first or CLAUDE_OK in (task.get("tags") or [])

    async def complete(self, provider: str, model: str, messages: list[dict], tools: list[dict] | None = None,
                       *, task: dict, run_id: str, strict: bool = False) -> Completion:
        killswitch.check()
        if provider == "claude":
            if task.get("pin_local"):
                raise PinnedLocal(f"task {task['id']} is pinned local")
            if not self.claude_allowed(task):  # the hard stop: no code path calls Claude without a human yes
                audit.log(self.conn, f"agent:{run_id}", "claude_refused", {"reason": "ask_first"},
                          task_id=task["id"], run_id=run_id)
                raise ClaudeNotAllowed(waiting_for_ok(task))
            if self.guest(task):  # never the admin's Claude: the owner's own account, caps and yes
                return await self._guest_complete(task, run_id, messages, tools, strict)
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
