"""Who handles this attempt? Rules first, then the escalation ladder.

Ladder: 1 local -> 2 local with a stricter prompt -> 3 Claude (gets task + local attempt + failure).
Escalation happens only on objective signals; a model's self-reported confidence is never consulted.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass

from . import killswitch

SIGNALS = {"malformed_tool_call", "schema_invalid", "tests_failed", "loop_detected", "step_limit",
           "reviewer_rejected", "refusal", "local_unavailable", "provider_error", "harness_failed"}


@dataclass
class Route:
    action: str  # run | hold | fail | refuse
    rung: int
    provider: str | None
    model: str | None
    reason: str


def _norm(p: str) -> str:
    return os.path.realpath(os.path.expanduser(p))


def path_matches(scope: str | None, pattern: str) -> bool:
    """'~/a/**' matches ~/a and everything below it; other globs use fnmatch."""
    if not scope:
        return False
    scope = os.path.normcase(_norm(scope))  # normcase: Windows paths ignore case and use either slash
    if pattern.endswith(("/**", "\\**")):
        base = os.path.normcase(_norm(pattern[:-3]))
        sep = os.path.sep  # "\\" on Windows, where normcase also turned every "/" into it
        return scope == base or scope.startswith(base.rstrip(sep) + sep)
    return fnmatch.fnmatch(scope, os.path.normcase(os.path.expanduser(pattern))) or scope == os.path.normcase(_norm(pattern))


def _match(rule, task) -> str | None:
    for t in task["tags"]:
        if t in rule.tags:
            return f"tag '{t}'"
    for p in rule.paths:
        if path_matches(task.get("scope_dir"), p):
            return f"path '{p}'"
    return None


def pin_reason(cfg, task) -> str | None:
    if task.get("pin_local"):
        return "task is pinned local"
    m = _match(cfg.router.pin_local, task)
    return f"pin-local rule ({m})" if m else None


def force_reason(cfg, task) -> str | None:
    m = _match(cfg.router.force_claude, task)
    return f"force-claude rule ({m})" if m else None


def needs_review(cfg, task) -> bool:
    return _match(cfg.router.review, task) is not None


def decide(cfg, task, rung: int, *, claude_unavailable: str | None, local_capable: bool = True,
           prior_signal: str | None = None) -> Route:
    if killswitch.engaged():
        return Route("refuse", rung, None, None, "kill switch engaged")
    pinned = pin_reason(cfg, task)
    reason = {1: "default: cheap first, local attempt",
              2: f"local attempt failed ({prior_signal}); retrying locally with a stricter prompt",
              3: f"local attempts failed ({prior_signal}); escalating to Claude"}.get(rung, "")

    if rung == 1 and not pinned:
        forced = force_reason(cfg, task)
        if forced:
            rung, reason = 3, f"{forced}: Claude handles this directly"
        elif not local_capable:
            rung, reason = 3, f"local model {cfg.local.model!r} failed the tool-call probe (chat only)"
    if rung == 2 and cfg.limits.max_local_retries < 1:
        rung, reason = 3, f"local attempt failed ({prior_signal}); local retries disabled, escalating"
    if prior_signal == "local_unavailable":
        rung, reason = 3, "local model server unreachable; escalating to Claude"

    if rung <= 2:
        if cfg.local.model:
            return Route("run", rung, "local", cfg.local.model, reason)
        rung, reason = 3, "no local model configured"

    if rung > 3:
        return Route("fail", rung, None, None, f"Claude attempt failed ({prior_signal}); nothing left to escalate to")
    if pinned:
        if prior_signal == "local_unavailable" or not cfg.local.model:
            return Route("hold", 3, None, None, f"{pinned}, and the local model is unavailable; held until it is back")
        return Route("fail", 3, None, None, f"{pinned}: Claude is never used, and local attempts failed ({prior_signal})")
    if claude_unavailable:
        return Route("hold", 3, None, None, f"needs Claude but {claude_unavailable}; held, local work continues")
    return Route("run", 3, "claude", cfg.claude.worker, reason)
