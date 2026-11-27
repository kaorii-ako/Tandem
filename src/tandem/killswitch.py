"""Global kill switch. State is a file (survives restarts, visible to every process);
the daemon is also signalled so it reacts immediately instead of on its next poll."""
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
    try:
        pid = int(pid_file().read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def _poke() -> None:
    pid = daemon_pid()
    if pid and pid != os.getpid():
        try:
            os.kill(pid, signal.SIGUSR1)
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
