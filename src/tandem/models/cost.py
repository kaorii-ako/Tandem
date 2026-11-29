"""Spend tracking and caps. The ledger is the messages table: no second source of truth."""
from __future__ import annotations

import json
from datetime import datetime, timezone


class BudgetExceeded(Exception):
    pass


def of(cfg, provider: str, model: str, tin: int, tout: int, cache_write: int = 0, cache_read: int = 0) -> float:
    if provider != "claude":
        return 0.0
    p = cfg.claude.prices.get(model)
    if not p:
        return 0.0
    return (tin * p.in_per_mtok + cache_write * p.in_per_mtok * 1.25
            + cache_read * p.in_per_mtok * 0.1 + tout * p.out_per_mtok) / 1e6


def estimate(cfg, model: str, messages: list[dict]) -> float:
    # ponytail: chars/3.5 token estimate and a 2k expected-output guess; use count_tokens if caps get tight
    p = cfg.claude.prices[model]
    tin = len(json.dumps(messages, default=str)) / 3.5
    tout = min(cfg.claude.max_tokens, 2000)
    return (tin * p.in_per_mtok + tout * p.out_per_mtok) / 1e6


def _day_start_utc() -> str:
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def spent_today(conn) -> float:
    """The machine owner's spend: excludes what other people spent on their own model accounts."""
    return conn.execute(
        "SELECT COALESCE(SUM(m.cost_usd),0) FROM messages m LEFT JOIN runs r ON m.run_id=r.id"
        " LEFT JOIN tasks t ON r.task_id=t.id WHERE m.created_at >= ? AND (t.owner_id IS NULL"
        " OR t.owner_id IN (SELECT id FROM users WHERE is_admin=1))", (_day_start_utc(),)).fetchone()[0]


def spent_task(conn, task_id: str) -> float:
    return conn.execute("SELECT COALESCE(SUM(m.cost_usd),0) FROM messages m JOIN runs r ON m.run_id=r.id"
                        " WHERE r.task_id=?", (task_id,)).fetchone()[0]


def over_daily(conn, cfg) -> str | None:
    spent = spent_today(conn)
    if spent >= cfg.budget.daily_usd:
        return f"daily cap ${cfg.budget.daily_usd:.2f} reached (spent ${spent:.4f})"
    return None


def check(conn, cfg, task: dict, model: str, messages: list[dict]) -> None:
    """Refuse a Claude call *before* it is sent if it could break a cap."""
    if model not in cfg.claude.prices:
        raise BudgetExceeded(f"no price configured for {model}; refusing to spend blind")
    est = estimate(cfg, model, messages)
    cap = task.get("budget_usd") or cfg.budget.per_task_usd
    spent = spent_task(conn, task["id"])
    if spent + est > cap:
        raise BudgetExceeded(f"per-task cap ${cap:.2f} (spent ${spent:.4f}, next call ~${est:.4f})")
    day = spent_today(conn)
    if day + est > cfg.budget.daily_usd:
        raise BudgetExceeded(f"daily cap ${cfg.budget.daily_usd:.2f} (spent ${day:.4f}, next call ~${est:.4f})")
