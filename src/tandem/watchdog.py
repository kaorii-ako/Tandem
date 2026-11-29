"""Watchdog: every few minutes, check the things that silently break a personal agent.

disk free, memory free, the local model server, runs that stopped making progress, failed systemd user
units. A problem is reported once when it starts and once when it clears (`watchdog_alert` audit
events, which the notifier turns into DMs). Open problems live in the kv table, so a restart doesn't
re-alert. The one fix it makes on its own: restarting Tandem's managed llama.cpp when it is down.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import httpx

from . import audit, killswitch
from .config import home
from .db import kv_get, kv_set

ACTIVE = "watchdog.active"


async def local_up(cfg) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            return (await c.get(cfg.local.base_url.rstrip("/") + "/models")).status_code < 500
    except httpx.HTTPError:
        return False


def mem_available_pct() -> float | None:
    """Linux /proc/meminfo, or GlobalMemoryStatusEx on Windows; None where neither is available."""
    from .system.procs import windows_memory
    if (w := windows_memory()):
        return 100.0 * w[1] / w[0] if w[0] else None
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        return 100.0 * info["MemAvailable"] / info["MemTotal"]
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return None


def failed_units() -> list[str]:
    if not shutil.which("systemctl"):
        return []
    try:
        out = subprocess.run(["systemctl", "--user", "--failed", "--no-legend", "--plain"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split()[0] for line in out.splitlines() if line.strip()]


class Watchdog:
    def __init__(self, daemon, *, probe=local_up, mem=mem_available_pct, units=failed_units, restart=None):
        self.d = daemon
        self.probe, self.mem, self.units = probe, mem, units
        self.restart = restart or self._restart_managed

    @property
    def cfg(self):
        return self.d.cfg

    @staticmethod
    def _restart_managed(cfg) -> None:
        from .system import llamacpp
        llamacpp.ensure_running(cfg)

    async def problems(self) -> dict[str, dict]:
        """key -> {check, message}. Empty when everything is fine."""
        w, cfg, conn = self.cfg.watchdog, self.cfg, self.d.conn
        out: dict[str, dict] = {}

        free_gb = shutil.disk_usage(home() if home().exists() else os.path.expanduser("~")).free / 1e9
        if free_gb < w.min_free_disk_gb:
            out["disk"] = {"check": "disk", "message": f"Only {free_gb:.1f} GB free where Tandem keeps its data "
                                                       f"({home()}). Sandboxes and model downloads need room."}

        pct = self.mem()
        if pct is not None and pct < w.min_free_mem_pct:
            out["memory"] = {"check": "memory", "message": f"Only {pct:.0f}% of memory is free. The local model may "
                                                           f"slow to a crawl or be killed."}

        if w.check_model and cfg.local.model and not await self.probe(cfg):
            msg = f"The local model server at {cfg.local.base_url} isn't answering."
            if cfg.local.managed and w.restart_model and not killswitch.engaged():
                try:
                    await asyncio.to_thread(self.restart, cfg)
                    audit.log(conn, "watchdog", "model_restarted", {"model": cfg.local.model})
                    if await self.probe(cfg):
                        msg = None
                        audit.log(conn, "watchdog", "watchdog_alert", {
                            "check": "model", "key": "restarted",
                            "message": f"The local model server was down; Tandem restarted {cfg.local.model}."})
                    else:
                        msg += " Tandem restarted it, but it still isn't answering."
                except Exception as e:  # report, don't crash the watchdog
                    msg += f" Restarting it failed: {str(e)[:300]}"
            if msg:
                out["model"] = {"check": "model", "message": msg + " Local tasks will wait."}

        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=w.stuck_minutes)).isoformat(timespec="milliseconds")
        for r in conn.execute(
                "SELECT t.id, CASE WHEN t.owner_id IS NULL OR t.owner_id IN (SELECT id FROM users WHERE is_admin=1)"
                " THEN t.title ELSE 'another user''s task' END AS title,"
                " COALESCE(MAX(m.created_at), r.started_at) AS last FROM tasks t"
                " JOIN runs r ON r.task_id=t.id AND r.status='running' LEFT JOIN messages m ON m.run_id=r.id"
                " WHERE t.status='running' GROUP BY t.id HAVING last < ?", (cutoff,)):
            out[f"stuck:{r['id']}"] = {"check": "stuck task", "message":
                f"“{r['title'][:80]}” ({r['id'][-8:]}) has made no progress for over {w.stuck_minutes:.0f} "
                f"minutes. Stop it with the kill switch or wait."}

        if w.systemd_units:
            for u in self.units():
                out[f"unit:{u}"] = {"check": "systemd unit", "message": f"The user service {u} has failed. "
                                                                         f"See: journalctl --user -u {u}"}
        return out

    async def tick(self) -> list[str]:
        """Run every check; alert on new problems and on recoveries. Returns the keys alerted."""
        if not self.cfg.watchdog.enabled:
            return []
        now_bad = await self.problems()
        before = json.loads(kv_get(self.d.conn, ACTIVE, "{}"))
        alerted = []
        for key, p in now_bad.items():
            if key not in before:
                audit.log(self.d.conn, "watchdog", "watchdog_alert", {**p, "key": key})
                alerted.append(key)
        for key, p in before.items():
            if key not in now_bad and not key.startswith("stuck:"):  # a stuck task ending is news enough
                audit.log(self.d.conn, "watchdog", "watchdog_alert", {
                    "check": p["check"], "key": f"{key}:ok", "message": f"Recovered: {p['check']} is fine again."})
                alerted.append(f"{key}:ok")
        kv_set(self.d.conn, ACTIVE, json.dumps(now_bad))
        return alerted

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:
                audit.log(self.d.conn, "watchdog", "watchdog_error", {"error": repr(e)[:300]})
            await asyncio.sleep(self.cfg.watchdog.interval_s)
