"""Autonomy: granted per directory and per tool. Only config grants it; nothing an agent reads can.

L0 suggest only  | L1 act in the sandbox | L2 external side effects -> always the approval queue.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass


GUEST_TOOLS = {"finish", "fs_list", "fs_read", "grep", "fs_write", "fs_delete", "shell", "web_fetch", "memory_search",
               "memory_note"}


@dataclass
class Decision:
    verdict: str  # allow | approve | deny
    reason: str


def no_access(cfg, scope_dir: str | None) -> str:
    """Why a task can't be pointed at this folder ("" when it can)."""
    if scope_dir and not rule_for(cfg, scope_dir):
        return (f"Tandem has no access to {scope_dir}. Grant it under Settings > Folder access "
                "(read-only or read-write) first.")
    return ""


def rule_for(cfg, scope_dir: str | None):
    """Most specific autonomy rule covering the folder (longest path wins)."""
    if not scope_dir:
        return None
    scope = os.path.realpath(scope_dir)
    best = None
    for r in cfg.autonomy:
        base = os.path.realpath(os.path.expanduser(r.path))
        if scope == base or scope.startswith(base.rstrip("/") + "/"):
            if best is None or len(base) > len(os.path.realpath(os.path.expanduser(best.path))):
                best = r
    return best


def level_for(cfg, task) -> str:
    if task.get("max_level") == "L0":
        return "L0"
    r = rule_for(cfg, task.get("scope_dir"))
    return r.level if r else ("L1" if not task.get("scope_dir") else "L0")


def shell_tier(cfg) -> str:
    """Shell runs in a network-less container when we can; otherwise every command needs approval."""
    return "sandbox_write" if cfg.sandbox.shell == "podman" and shutil.which("podman") else "external"


def decide(cfg, task, tool) -> Decision:
    if tool.name == "finish":
        return Decision("allow", "always")
    r = rule_for(cfg, task.get("scope_dir"))
    if task.get("scope_dir") and not r:
        return Decision("deny", "this folder is not shared with Tandem (Settings > Folders)")
    if r and r.tools and tool.name not in r.tools:
        return Decision("deny", f"{tool.name} is not in the allowed tools for {r.path}")
    if task.get("tools") is not None and tool.name not in task["tools"]:
        return Decision("deny", f"{tool.name} is not one of this agent's tools")
    if not task.get("owner_admin", True):
        # another person's task on this machine: built-in sandbox tools only. Allowlist, so MCP servers, connected
        # accounts, email, HTTP POST and anything added later stay with the machine's owner.
        if tool.name not in GUEST_TOOLS or tool.tier == "external":
            return Decision("deny", "in a shared install only admins' tasks can use accounts, MCP tools or act outside")
    account = getattr(tool, "account", "")
    if account:
        from .connectors import connected
        if not connected(cfg, account):
            return Decision("deny", f"{account} is not connected")
        allowed = task.get("space_accounts")
        if allowed is not None and account not in allowed:
            return Decision("deny", f"this space may not use the {account} account")
    if tool.name == "web_fetch" and task.get("pin_local"):
        return Decision("deny", "pinned-local tasks make no network requests (private data could leak in the URL)")
    level = level_for(cfg, task)
    if tool.tier == "read":
        return Decision("allow", f"read-only tool at {level}")
    if tool.tier == "sandbox_write":
        if level == "L1":
            return Decision("allow", "L1: writes stay in the sandbox")
        return Decision("deny", "L0 folder: suggest only, no changes")
    # external
    if task.get("max_level") != "L2":
        return Decision("deny", "this task may not request external actions (proposal-originated tasks are capped at L1)")
    return Decision("approve", "external side effect: a human must approve")
