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
            elif provider == "claude_code" or (
                    provider == "claude" and self.cfg.claude.backend == "claude_code"):
                from .claude_code import ClaudeCodeClient
                self.clients[provider] = ClaudeCodeClient(self.cfg.claude)
            else:
                from .claude import ClaudeClient
                self.clients[provider] = ClaudeClient(self.cfg.claude)
        return self.clients[provider]

    @property
    def claude_provider(self) -> str:
        return "claude_code" if self.cfg.claude.backend == "claude_code" else "claude"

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

    def claude_unavailable(self, model: str | None = None, task: dict | None = None,
                           run_id: str | None = None) -> str | None:
        """Why Claude can't be used right now (for this task, if given), or None if it can."""
        if self.cfg.claude.backend == "claude_code":
            if self.cfg.public.enabled:
                return "Claude Code is disabled in public mode"
            if task is not None:
                if not task.get("owner_admin", True):
                    return "Claude Code is admin-only"
                if not self.claude_allowed(task):  # scheduled/proactive work never has this tag unless a human added it
                    return waiting_for_ok(task)
                if task.get("pin_local"):
                    return "task is pinned local"
                if not (run_id and self._claude_code_reserved(run_id)):  # a run's steps share one reservation
                    capped = self._claude_code_cap(task)
                    if capped:
                        return capped
            from .claude_code import executable
            return None if executable() else "Claude Code CLI is not on PATH"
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
        if self.cfg.claude.backend == "claude_code":
            return CLAUDE_OK in (task.get("tags") or [])
        return not self.cfg.claude.ask_first or CLAUDE_OK in (task.get("tags") or [])

    def _claude_code_reserved(self, run_id: str) -> bool:
        return bool(self.conn.execute("SELECT 1 FROM claude_code_runs WHERE run_id=?", (run_id,)).fetchone())

    def _claude_code_cap(self, task: dict) -> str | None:
        from ..models.cost import _day_start_utc
        per_task = self.conn.execute(
            "SELECT COUNT(*) FROM claude_code_runs WHERE task_id=?", (task["id"],)).fetchone()[0]
        if per_task >= self.cfg.claude.max_runs_per_task:
            return f"Claude Code per-task run cap ({self.cfg.claude.max_runs_per_task}) reached"
        daily = self.conn.execute(
            "SELECT COUNT(*) FROM claude_code_runs WHERE started_at >= ?", (_day_start_utc(),)).fetchone()[0]
        if daily >= self.cfg.claude.max_daily_runs:
            return f"Claude Code daily run cap ({self.cfg.claude.max_daily_runs}) reached"
        return None

    def _reserve_claude_code_run(self, task: dict, run_id: str) -> str | None:
        from ..db import now, tx
        with tx(self.conn):
            if self._claude_code_reserved(run_id):
                return None  # one reservation per Tandem run: its steps share the same CLI run
            reason = self._claude_code_cap(task)
            if reason:
                return reason
            self.conn.execute("INSERT INTO claude_code_runs (run_id,task_id,started_at) VALUES (?,?,?)",
                              (run_id, task["id"], now()))
        return None

    async def complete(self, provider: str, model: str, messages: list[dict], tools: list[dict] | None = None,
                       *, task: dict, run_id: str, strict: bool = False) -> Completion:
        killswitch.check()
        if provider == "claude" and self.cfg.claude.backend == "claude_code":
            provider, model = self.claude_provider, "Claude Code (subscription CLI)"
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
        if provider == "claude_code":
            reason = self.claude_unavailable(task=task, run_id=run_id)
            if reason:
                audit.log(self.conn, f"agent:{run_id}", "claude_refused", {"reason": reason},
                          task_id=task["id"], run_id=run_id)
                raise ClaudeNotAllowed(reason)
            from ..config import home
            from ..system.procs import InstanceLock
            lock = InstanceLock(home() / "claude-code.lock")
            if not lock.acquire():
                audit.log(self.conn, f"agent:{run_id}", "claude_refused", {"reason": "another CLI run is active"},
                          task_id=task["id"], run_id=run_id)
                raise ClaudeNotAllowed("Claude Code is already running; parallel runs are disabled")
            try:
                reason = self._reserve_claude_code_run(task, run_id)
                if reason:
                    raise ClaudeNotAllowed(reason)
                # Get the sandbox from the run (stored when the run was started)
                sb_ref = self.conn.execute("SELECT sandbox_ref FROM runs WHERE id=?", (run_id,)).fetchone()
                if not sb_ref or not sb_ref[0]:
                    raise Unavailable("no sandbox reference for this run; cannot confine Claude Code")
                from ..sandbox import Sandbox
                sb = Sandbox.from_ref(sb_ref[0])
                from .claude_code import run_in_podman, _prompt
                allowed = [tool for tool in (tools or []) if tool.get("name") in
                           {"finish", "fs_list", "fs_read", "fs_write", "grep"}]
                prompt = _prompt(messages, allowed)
                comp = await run_in_podman(self.cfg.claude, sb, prompt, allowed, self.cfg.claude.timeout_s)
            except ClaudeNotAllowed as e:
                audit.log(self.conn, f"agent:{run_id}", "claude_refused", {"reason": str(e)},
                          task_id=task["id"], run_id=run_id)
                raise
            except Unavailable as e:  # a started CLI run failed: not a policy refusal
                audit.log(self.conn, f"agent:{run_id}", "claude_code_failed", {"reason": str(e)},
                          task_id=task["id"], run_id=run_id)
                raise
            finally:
                lock.release()
            comp.cost_usd = 0.0
        else:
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
