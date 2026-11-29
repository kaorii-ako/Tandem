"""Triggers: cron schedules, file events (polling, no extra deps) and webhooks (see web/app.py).

Triggered tasks run with the autonomy their folder grants; anything they read from the event itself
(changed paths, webhook payloads) is attached as untrusted input, never as instructions.
"""
from __future__ import annotations

import asyncio
import fnmatch
import os
from datetime import datetime
from pathlib import Path

from . import audit, tasks


def _field(spec: str, value: int, lo: int, hi: int) -> bool:
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/")
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = map(int, part.split("-"))
        else:
            a = b = int(part)
            if step > 1:
                b = hi
        if a <= value <= b and (value - a) % step == 0:
            return True
    return False


def cron_match(expr: str, dt: datetime) -> bool:
    """Standard 5-field cron: minute hour day-of-month month day-of-week (0 or 7 = Sunday)."""
    m, h, dom, mon, dow = expr.split()
    wd = (dt.weekday() + 1) % 7  # Python Monday=0 -> cron Sunday=0
    dow_ok = _field(dow, wd, 0, 7) or (wd == 0 and _field(dow, 7, 0, 7))
    dom_ok = _field(dom, dt.day, 1, 31)
    day_ok = (dom_ok or dow_ok) if (dom != "*" and dow != "*") else (dom_ok and dow_ok)
    return _field(m, dt.minute, 0, 59) and _field(h, dt.hour, 0, 23) and _field(mon, dt.month, 1, 12) and day_ok


def create_from_template(conn, tpl, source: str, inputs: list | None = None) -> str:
    return tasks.create(conn, tpl.spec, title=tpl.title, source=source, scope_dir=tpl.scope_dir,
                        tags=tpl.tags, verify=tpl.verify, inputs=inputs, actor=f"trigger:{source}")


def snapshot(path: str, pattern: str) -> dict[str, float]:
    out = {}
    root = Path(path).expanduser()
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for f in files:
            if fnmatch.fnmatch(f, pattern):
                p = os.path.join(dirpath, f)
                try:
                    out[p] = os.stat(p).st_mtime
                except OSError:
                    pass
    return out


class Scheduler:
    def __init__(self, daemon):
        self.d = daemon
        self.last_minute: str | None = None
        self.watch_state: dict[str, dict[str, float]] = {}
        self.watch_next: dict[str, float] = {}

    def tick_cron(self, now: datetime) -> list[str]:
        key = now.strftime("%Y%m%d%H%M")
        if key == self.last_minute:
            return []
        self.last_minute = key
        created = []
        for s in self.d.cfg.schedules:
            if cron_match(s.cron, now):
                created.append(create_from_template(self.d.conn, s.task, "cron"))
                audit.log(self.d.conn, "trigger:cron", "schedule_fired", {"name": s.name}, task_id=created[-1])
        from .spaces import due_agents, run_agent
        for a in due_agents(self.d.conn, now):
            created.append(run_agent(self.d.conn, a["id"], "trigger:agent", user=None))
            audit.log(self.d.conn, "trigger:agent", "agent_fired", {"agent": a["id"], "name": a["name"]},
                      task_id=created[-1])
        return created

    def tick_watches(self, mono: float) -> list[str]:
        created = []
        for w in self.d.cfg.watches:
            if mono < self.watch_next.get(w.name, 0):
                continue
            self.watch_next[w.name] = mono + w.interval_s
            cur = snapshot(w.path, w.glob)
            prev = self.watch_state.get(w.name)
            self.watch_state[w.name] = cur
            if prev is None:
                continue  # first scan is the baseline
            changed = sorted({p for p in cur if prev.get(p) != cur[p]} | (set(prev) - set(cur)))
            if changed:
                tid = create_from_template(self.d.conn, w.task, "file_event",
                                           inputs=[f"changed files under {w.path}:\n" + "\n".join(changed[:200])])
                audit.log(self.d.conn, "trigger:file_event", "watch_fired", {"name": w.name, "n": len(changed)}, task_id=tid)
                created.append(tid)
        return created

    async def maybe_consolidate(self, now: datetime) -> None:
        if cron_match(self.d.cfg.memory.consolidate_cron, now):
            from .memory.consolidate import consolidate
            await consolidate(self.d.conn, self.d.cfg, self.d.gw)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            if not self.d.killed:
                now = datetime.now()
                fresh_minute = now.strftime("%Y%m%d%H%M") != self.last_minute
                made = self.tick_cron(now) + self.tick_watches(loop.time())
                if fresh_minute:
                    await self.maybe_consolidate(now)
                if made:
                    self.d.poke()
            await asyncio.sleep(1)


if __name__ == "__main__":
    assert cron_match("0 3 * * *", datetime(2026, 1, 1, 3, 0))
    assert not cron_match("0 3 * * *", datetime(2026, 1, 1, 3, 1))
    assert cron_match("*/15 9-17 * * 1-5", datetime(2026, 11, 27, 9, 45))  # Friday
    assert not cron_match("*/15 9-17 * * 1-5", datetime(2026, 11, 28, 9, 45))  # Saturday
    assert cron_match("0 0 * * 0", datetime(2026, 11, 29, 0, 0)) and cron_match("0 0 * * 7", datetime(2026, 11, 29, 0, 0))
    assert cron_match("0 0 1 * 1", datetime(2026, 11, 30, 0, 0))  # dom OR dow when both restricted (Monday)
    print("ok")
