"""The background daemon: picks up queued tasks, runs them, halts everything on the kill switch."""
from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time

import httpx

from . import audit, config as config_mod, killswitch, tasks
from .agent.loop import Ctx, run_task
from .db import now
from .models.gateway import Gateway
from .system.awake import Awake


class Daemon:
    def __init__(self, cfg, conn, clients: dict | None = None, poll_s: float = 0.5):
        self.cfg, self.conn, self.poll_s = cfg, conn, poll_s
        self.clients = clients
        self.running: dict[str, asyncio.Task] = {}
        self.awake = Awake()
        self.killed = killswitch.engaged()
        self.started = time.time()
        self.last_activity = time.time()
        self.holding = False  # an update is about to restart Tandem: start nothing new
        self.extras: list = []  # scheduler, proposer: coroutines started alongside
        self.mcp_tools: list = []
        self._wake = asyncio.Event()
        self.build()

    def build(self) -> None:
        self.gw = Gateway(self.cfg, self.conn, self.clients)
        self.ctx = Ctx(self.cfg, self.conn, self.gw)
        self.memory = self.ctx.memory
        for t in getattr(self, "mcp_tools", []):
            self.ctx.tools.add(t)

    def reload(self) -> None:
        """Pick up a newly written tandem.yaml (e.g. after onboarding)."""
        self.cfg = config_mod.load()
        self.build()
        audit.log(self.conn, "daemon", "config_reloaded", {"local_model": self.cfg.local.model})

    # ---------- kill switch ----------

    def kill(self, reason: str = "", actor: str = "daemon") -> float:
        """Engage and cancel every running agent. Returns seconds taken."""
        t0 = time.perf_counter()
        if not killswitch.engaged():
            killswitch.engage(reason)
        self.killed = True
        for t in list(self.running.values()):
            t.cancel()
        audit.log(self.conn, actor, "kill_engaged", {"reason": reason, "cancelled": len(self.running)})
        return time.perf_counter() - t0

    def release(self, actor: str = "daemon") -> None:
        killswitch.release()
        self.killed = False
        audit.log(self.conn, actor, "kill_released", {})
        self._wake.set()

    def _on_signal(self) -> None:
        if killswitch.engaged() and not self.killed:
            self.kill("signal from tandem kill", actor="human:cli")
        elif not killswitch.engaged() and self.killed:
            self.killed = False
            self._wake.set()

    # ---------- work ----------

    def recover(self) -> None:
        """Tasks left 'running' by a crash go back to the queue; their runs are closed."""
        stale = tasks.by_status(self.conn, "running", "waiting_approval")
        for t in stale:
            self.conn.execute("UPDATE runs SET status='failed', fail_signal='daemon_restart', ended_at=?"
                              " WHERE task_id=? AND status='running'", (now(), t["id"]))
            self.conn.execute("UPDATE approvals SET status='expired', decided_by='system:timeout', decided_at=?"
                              " WHERE status='pending' AND run_id IN (SELECT id FROM runs WHERE task_id=?)",
                              (now(), t["id"]))
            tasks.set_status(self.conn, t["id"], "queued", "requeued after daemon restart")

    async def _run(self, task_id: str) -> None:
        try:
            t = tasks.get(self.conn, task_id)
            if "capture" in t["tags"]:
                from .capture import run as run_capture
                await run_capture(self.ctx, task_id)
            elif "team" in t["tags"] and not t["parent_id"]:
                from .teams import run_team
                await run_team(self.ctx, task_id)
            else:
                await run_task(self.ctx, task_id)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # never let one task take the daemon down
            audit.log(self.conn, "daemon", "task_crashed", {"error": repr(e)[:500]}, task_id=task_id)
        finally:
            self.running.pop(task_id, None)
            self.last_activity = time.time()
            self._wake.set()

    def _spawn(self) -> None:
        free = self.cfg.daemon.concurrency - len(self.running)
        if free <= 0 or self.killed or self.holding:
            return
        for t in self.conn.execute("SELECT id FROM tasks WHERE status='queued' AND parent_id IS NULL AND id NOT IN (%s)"
                                   " ORDER BY created_at LIMIT ?" % ",".join("?" * len(self.running)),
                                   (*self.running, free)).fetchall():
            self.running[t["id"]] = asyncio.create_task(self._run(t["id"]))
            self.last_activity = time.time()

    async def _local_up(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2) as c:
                return (await c.get(self.cfg.local.base_url.rstrip("/") + "/models")).status_code < 500
        except httpx.HTTPError:
            return False

    async def requeue_held(self) -> int:
        """Degrade gracefully: held work resumes when what it waited for comes back."""
        held = tasks.by_status(self.conn, "held_for_claude")
        if not held:
            return 0
        local_ok = None
        n = 0
        for t in held:
            reason = t["result"] or ""
            if "per-task cap" in reason:
                continue  # needs a human to raise the cap
            if t["pin_local"]:
                local_ok = await self._local_up() if local_ok is None else local_ok
                ok = local_ok
            else:  # per task: one waiting for a human OK stays held until it gets one
                ok = self.gw.claude_unavailable(task=t) is None
            if ok:
                tasks.set_status(self.conn, t["id"], "queued", "resuming: " + reason[:200])
                n += 1
        return n

    async def run(self, stop: asyncio.Event | None = None) -> None:
        loop = asyncio.get_running_loop()
        pid = killswitch.pid_file()
        pid.parent.mkdir(parents=True, exist_ok=True)
        pid.write_text(str(os.getpid()))
        try:
            loop.add_signal_handler(getattr(signal, "SIGUSR1"), self._on_signal)
        except (AttributeError, NotImplementedError, RuntimeError, ValueError):
            pass  # Windows (no SIGUSR1), or not the main thread (tests): the 0.1 s file poll does it
        self.recover()
        audit.log(self.conn, "daemon", "daemon_started", {"pid": os.getpid()})
        extras = [asyncio.create_task(c) for c in self.extras]
        last_requeue = 0.0
        try:
            while not (stop and stop.is_set()):
                if killswitch.engaged() != self.killed:  # file changed under us (another process)
                    if killswitch.engaged():
                        self.kill("kill file present", actor="human:cli")
                    else:
                        self.killed = False
                if not self.killed:
                    try:
                        if time.time() - last_requeue > 60:
                            last_requeue = time.time()
                            await self.requeue_held()
                        self._spawn()
                    except Exception as e:  # one bad pass (a locked or full disk) must not stop every agent for good
                        with contextlib.suppress(Exception):
                            audit.log(self.conn, "daemon", "daemon_error", {"error": repr(e)[:500]})
                        await asyncio.sleep(2)
                self.awake.set(self.cfg.daemon.keep_awake and bool(self.running))
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), 0.1 if self.killed or self.running else self.poll_s)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.awake.set(False)
            for t in [*self.running.values(), *extras]:
                t.cancel()
            await asyncio.gather(*self.running.values(), *extras, return_exceptions=True)
            if pid.exists() and pid.read_text() == str(os.getpid()):
                pid.unlink()
            audit.log(self.conn, "daemon", "daemon_stopped", {})

    def cancel(self, task_id: str, why: str = "stopped by you") -> bool:
        """Stop one running task. Call from the event loop. Returns whether it was running."""
        t = self.running.get(task_id)
        if not t:
            return False
        t.tandem_reason = why  # read by the agent loop when it marks the run killed
        t.cancel()
        return True

    def poke(self) -> None:
        self._wake.set()
