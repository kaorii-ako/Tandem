"""Starting, checking and stopping child processes the same way on Linux, macOS and Windows.

POSIX: children start in their own session (process group) and are stopped with SIGTERM to the group, then SIGKILL.
Windows: children start in a new process group (CREATE_NEW_PROCESS_GROUP, no console window) and are stopped with
`taskkill /T` (the whole tree), then `taskkill /T /F` after the grace period. os.kill(pid, 0) is not a liveness
check on Windows (it terminates the process), so pid_alive uses OpenProcess instead.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import signal
import subprocess
import time

WINDOWS = os.name == "nt"
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def spawn_kwargs(detached: bool = False) -> dict:
    """Popen / create_subprocess_exec keyword arguments that put the child in its own group."""
    if WINDOWS:
        flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | (DETACHED_PROCESS if detached else 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def pid_runs(pid: int | None, name: str) -> bool:
    """`pid` is alive and still the program we started (a stale pid file can point at a reused pid)."""
    if not pid_alive(pid):
        return False
    try:
        return name in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:  # shortcut: no /proc (Windows, macOS) means we trust the pid; check the image name if it bites
        return not Path("/proc/self").exists()


def _taskkill(pid: int, force: bool, wait: bool) -> None:
    argv = ["taskkill", "/PID", str(pid), "/T", *(["/F"] if force else [])]
    if wait:
        subprocess.run(argv, capture_output=True, creationflags=CREATE_NO_WINDOW)
    else:  # from the event loop (kill switch, cancel): start it and move on, so many stops never queue up
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)


def terminate_tree(pid: int, wait: bool = False) -> None:
    """Ask the process and its children to stop."""
    if WINDOWS:
        _taskkill(pid, force=False, wait=wait)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def kill_tree(pid: int, wait: bool = True) -> None:
    """Stop the process and its children now. On Windows this waits for taskkill; from the event loop use
    kill_tree_async, which waits in a worker thread."""
    if WINDOWS:
        _taskkill(pid, force=True, wait=wait)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


async def kill_tree_async(pid: int) -> None:
    """kill_tree for the event loop (kill switch, cancel). On Windows, taskkill /T must walk the tree before the
    parent is killed, or the grandchildren are orphaned and keep the output pipe open; running it in a thread
    keeps the loop free, so many stops run at once instead of queueing."""
    if WINDOWS:
        await asyncio.to_thread(_taskkill, pid, True, True)
    else:
        kill_tree(pid)  # killpg: instant


def stop_tree(pid: int, grace_s: float = 5.0) -> None:
    """Terminate politely, wait up to grace_s, then force."""
    if not pid_alive(pid):
        return
    terminate_tree(pid, wait=True)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return
        time.sleep(0.1)
    kill_tree(pid, wait=True)


def shell_argv(command: str) -> list[str]:
    """One shell command line on this OS (POSIX sh, or cmd.exe on Windows)."""
    if WINDOWS:
        return ["cmd.exe", "/d", "/s", "/c", command]
    return ["sh", "-c", command]


class InstanceLock:
    """One Tandem daemon per data folder: an OS file lock that is released if the process dies."""

    def __init__(self, path):
        self.path, self.f = path, None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+")  # noqa: SIM115 (held for the daemon's lifetime)
        try:
            if WINDOWS:
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def release(self) -> None:
        if self.f:
            self.f.close()
            self.f = None


def windows_memory() -> tuple[float, float] | None:
    """(total GB, available GB) from GlobalMemoryStatusEx; None off Windows."""
    if not WINDOWS:
        return None
    import ctypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):  # type: ignore[attr-defined]
        return None
    return m.ullTotalPhys / 1073741824, m.ullAvailPhys / 1073741824


def rmtree(path, ignore_errors: bool = False) -> None:
    """shutil.rmtree that also removes read-only files (git's object files are read-only on Windows)."""
    import shutil
    import stat

    def force(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            if not ignore_errors:
                raise
    shutil.rmtree(path, onexc=force)
