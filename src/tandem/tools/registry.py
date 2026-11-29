"""Tool registry and the single execution path every tool call goes through.

kill check -> schema validation -> permission decision -> (approval) -> run -> taint -> audit
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import httpx
import jsonschema

from .. import approvals, audit, killswitch, permissions, tasks
from ..agent.prompts import data_block


class NotConnected(Exception):
    """A connector's account isn't connected (no token)."""


class SchemaInvalid(Exception):
    """Tool arguments failed validation: an objective escalation signal."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    tier: str  # read | sandbox_write | external
    fn: Callable[["Env", dict], Awaitable[str]]
    untrusted_output: bool = False  # output came from outside (files, web, email): taints the run
    timeout_s: float = 300
    account: str = ""  # connector account this tool uses (github, google...); "" = built-in

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class Env:
    """What a tool may touch during one run."""
    cfg: object
    conn: object
    task: dict
    run_id: str
    sandbox: object
    tainted: bool = False
    extra: dict = field(default_factory=dict)  # e.g. memory store, gateway, provider

    def taint(self) -> None:
        if not self.tainted:
            self.tainted = True
            self.conn.execute("UPDATE runs SET tainted=1 WHERE id=?", (self.run_id,))


class Registry:
    def __init__(self, tools: list[Tool] | None = None):
        self.tools: dict[str, Tool] = {}
        for t in tools or []:
            self.add(t)

    def add(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def offered(self, cfg, task) -> list[Tool]:
        """Tools the model is shown: everything not flatly denied for this task."""
        return [t for t in self.tools.values() if permissions.decide(cfg, task, t).verdict != "deny"]

    async def execute(self, env: Env, name: str, args: dict, rationale: str = "") -> tuple[str, bool]:
        """Returns (content for the model, is_error)."""
        killswitch.check()
        actor = f"agent:{env.run_id}"
        tool = self.tools.get(name)
        if not tool:
            raise SchemaInvalid(f"unknown tool {name!r}")
        try:
            jsonschema.validate(args, tool.parameters)
        except jsonschema.ValidationError as e:
            raise SchemaInvalid(f"{name}: {e.message}") from e
        d = permissions.decide(env.cfg, env.task, tool)
        audit.log(env.conn, actor, "tool_call", {"tool": name, "args": args, "tier": tool.tier,
                                                 "decision": d.verdict, "reason": d.reason, "tainted": env.tainted},
                  task_id=env.task["id"], run_id=env.run_id)
        if d.verdict == "deny":
            return f"Denied: {d.reason}", True
        if d.verdict == "approve":
            aid = approvals.request(env.conn, env.run_id, env.task["id"], name, args, tool.tier, rationale, env.tainted)
            tasks.set_status(env.conn, env.task["id"], "waiting_approval")
            status, note = await approvals.wait(env.conn, aid, env.cfg.limits.approval_timeout_s)
            tasks.set_status(env.conn, env.task["id"], "running")
            if status != "approved":
                return f"A human {status} this action{': ' + note if note else ''}. Do not retry it.", True
        try:
            out = await asyncio.wait_for(tool.fn(env, args), tool.timeout_s)
            is_error = False
        except (PermissionError, FileNotFoundError, IsADirectoryError, NotADirectoryError, ValueError, OSError) as e:
            out, is_error = f"Error: {e}", True
        except (httpx.HTTPError, NotConnected) as e:  # connectors: offline, timeouts, account not connected
            out, is_error = f"Error: {type(e).__name__}: {e}", True
        except asyncio.TimeoutError:
            out, is_error = f"Error: {name} timed out after {tool.timeout_s:.0f}s", True
        limit = env.cfg.limits.tool_output_chars
        if len(out) > limit:
            out = out[:limit] + f"\n...[truncated {len(out) - limit} chars]"
        if tool.untrusted_output and not is_error:
            env.taint()
            out = data_block(f"{name}:{json.dumps(args)[:120]}", out)
        audit.log(env.conn, actor, "tool_result", {"tool": name, "error": is_error, "chars": len(out),
                                                   "preview": out[:300]}, task_id=env.task["id"], run_id=env.run_id)
        return out, is_error
