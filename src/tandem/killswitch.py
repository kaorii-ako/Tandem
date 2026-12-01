"""Global kill switch. State is a file (survives restarts, visible to every process on every OS).

How it stops things, on Linux, macOS and Windows alike:
- every model and tool call checks the file first (`check()` raises Killed), so an agent stops between steps;
- the daemon polls the file every 0.1 s while anything runs and cancels every running task at once (in-flight
  HTTP requests and child processes included), so nothing waits for the next step;
- where the OS has SIGUSR1 (not Windows), the daemon is also signalled so an idle daemon reacts at once.
The halt-time guarantee (under one second) therefore never depends on a signal."""
from __future__ import annotations

import asyncio
import os
import signal

from .config import home


class Killed(Exception):
    """Raised at every model/tool call boundary while the kill switch is engaged."""


def kill_file():
    return home() / "KILL"


def pid_file():
    return home() / "daemon.pid"


def engaged() -> bool:
    return kill_file().exists()


def check() -> None:
    if engaged():
        raise Killed("kill switch engaged")


def daemon_pid() -> int | None:
    from .system.procs import InstanceLock, pid_alive  # os.kill(pid, 0) would *terminate* the process on Windows
    lock = InstanceLock(home() / "daemon.lock")
    if lock.acquire():
        lock.release()
        return None
    try:
        pid = int(pid_file().read_text())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def _poke() -> None:
    sig = getattr(signal, "SIGUSR1", None)
    if sig is None:
        return  # Windows: the daemon's 0.1 s poll of the kill file does it
    pid = daemon_pid()
    if pid and pid != os.getpid():
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def engage(reason: str = "") -> None:
    kill_file().parent.mkdir(parents=True, exist_ok=True)
    kill_file().write_text(reason or "engaged")
    _poke()


def release() -> None:
    kill_file().unlink(missing_ok=True)
    _poke()


async def guard(coro, poll_s: float = 0.1):
    """Run `coro`, cancelling it within `poll_s` of the kill switch engaging.
    Used for inline (no-daemon) runs; the daemon cancels its tasks directly."""
    task = asyncio.ensure_future(coro)
    while not task.done():
        if engaged():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            raise Killed("kill switch engaged")
        await asyncio.wait({task}, timeout=poll_s)
    return task.result()
