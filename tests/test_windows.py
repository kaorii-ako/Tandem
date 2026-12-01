"""Windows code paths, run on any OS with the platform mocked where that is honest.

The kill switch test is real on every OS: it removes SIGUSR1 (as on Windows), engages the switch the way another
process would (the file only), and measures how long the daemon takes to stop a running agent.
"""
import asyncio
import io
import json
import os
import signal
import sys
import time
import types
import zipfile
from pathlib import Path

import pytest

from evals.harness import make_cfg
from tandem import config, db, killswitch, resources, tasks
from tandem.system import claude_auth, desktop, llamacpp, procs, service


# ---------- kill switch without SIGUSR1 ----------

def test_kill_switch_halts_a_running_agent_in_under_a_second_without_sigusr1(tmp_path, monkeypatch):
    from tandem.daemon import Daemon
    from tandem.models import fake
    monkeypatch.delattr(signal, "SIGUSR1", raising=False)
    cfg = make_cfg(tmp_path, {})
    conn = db.connect(tmp_path / "k.db", embed_dim=4)

    class Slow(fake.FakeClient):
        async def complete(self, *a, **k):
            await asyncio.sleep(60)

    async def go():
        d = Daemon(cfg, conn, clients={"local": Slow([]), "claude": Slow([])}, poll_s=0.5)
        stop = asyncio.Event()
        run = asyncio.create_task(d.run(stop))
        tid = tasks.create(conn, "think for a long time")
        d.poke()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if tid in d.running and tasks.get(conn, tid)["status"] == "running":
                break
        assert tid in d.running
        t0 = time.perf_counter()
        killswitch.engage("test")  # what `tandem kill` in another process does on Windows: write the flag file
        while d.running or tasks.get(conn, tid)["status"] != "cancelled":
            await asyncio.sleep(0.005)
            assert time.perf_counter() - t0 < 2, "agent still running"
        took = time.perf_counter() - t0
        stop.set()
        await run
        return tid, took
    tid, took = asyncio.run(go())
    killswitch.release()
    assert took < 1.0, f"halt took {took:.3f}s"
    assert tasks.get(conn, tid)["result"] == "halted by kill switch"
    assert conn.execute("SELECT status FROM runs WHERE task_id=?", (tid,)).fetchone()[0] == "killed"


def test_kill_switch_poke_skips_signals_where_there_are_none(monkeypatch):
    monkeypatch.delattr(signal, "SIGUSR1", raising=False)
    sent = []
    monkeypatch.setattr(os, "kill", lambda *a: sent.append(a))
    killswitch.engage("x")
    killswitch.release()
    assert sent == []  # and no AttributeError


def test_daemon_pid_never_uses_os_kill_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "WINDOWS", True)
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    seen = []
    monkeypatch.setattr(procs, "pid_alive", lambda pid: seen.append(pid) or True)
    monkeypatch.setattr(os, "kill", lambda *a: (_ for _ in ()).throw(AssertionError("os.kill would terminate it")))

    class HeldLock:
        def __init__(self, path):
            pass

        def acquire(self):
            return False

    monkeypatch.setattr(procs, "InstanceLock", HeldLock)
    killswitch.pid_file().parent.mkdir(parents=True, exist_ok=True)
    killswitch.pid_file().write_text("4242")
    assert killswitch.daemon_pid() == 4242 and seen == [4242]


def test_daemon_pid_ignores_stale_pid_when_instance_lock_is_free(tmp_path, monkeypatch):
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    monkeypatch.setattr(procs, "pid_alive", lambda pid: True)
    killswitch.pid_file().write_text("3")
    assert killswitch.daemon_pid() is None


# ---------- child processes ----------

def test_spawn_and_stop_on_windows_use_process_groups_and_taskkill(monkeypatch):
    monkeypatch.setattr(procs, "WINDOWS", True)
    kw = procs.spawn_kwargs(detached=True)
    assert kw == {"creationflags": procs.CREATE_NEW_PROCESS_GROUP | procs.CREATE_NO_WINDOW | procs.DETACHED_PROCESS}
    calls = []
    monkeypatch.setattr(procs.subprocess, "run", lambda argv, **k: calls.append(argv))
    alive = iter([True, True, True, True])
    monkeypatch.setattr(procs, "pid_alive", lambda pid: next(alive, True))
    procs.stop_tree(77, grace_s=0.2)
    assert calls == [["taskkill", "/PID", "77", "/T"], ["taskkill", "/PID", "77", "/T", "/F"]]
    assert procs.shell_argv("pytest -q") == ["cmd.exe", "/d", "/s", "/c", "pytest -q"]


def test_kill_tree_async_on_windows_runs_stops_side_by_side(monkeypatch):
    """Cancel handlers stop children from the event loop: each taskkill waits in a thread, so four stops that
    take 0.3 s each finish together, and the loop stays free meanwhile."""
    monkeypatch.setattr(procs, "WINDOWS", True)
    calls = []

    def slow_run(argv, **k):
        time.sleep(0.3)
        calls.append(argv)
    monkeypatch.setattr(procs.subprocess, "run", slow_run)

    async def go():
        t0 = time.perf_counter()
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.02)
                ticks += 1
        tk = asyncio.create_task(ticker())
        await asyncio.gather(*(procs.kill_tree_async(p) for p in (1, 2, 3, 4)))
        tk.cancel()
        return time.perf_counter() - t0, ticks
    took, ticks = asyncio.run(go())
    assert took < 0.9 and ticks >= 5, (took, ticks)
    assert sorted(calls) == sorted(["taskkill", "/PID", str(p), "/T", "/F"] for p in (1, 2, 3, 4))


def test_kill_switch_halts_running_commands_in_under_a_second(tmp_path):
    """Several agents each running a long shell command: the halt still takes well under a second."""
    from tandem import sandbox

    async def go():
        cmd = procs.shell_argv(f'"{sys.executable}" -c "import time; time.sleep(60)"')
        jobs = [asyncio.create_task(sandbox.run_cmd(cmd, tmp_path, 120)) for _ in range(4)]
        await asyncio.sleep(1.0)  # all four are running
        t0 = time.perf_counter()
        for j in jobs:
            j.cancel()
        res = await asyncio.gather(*jobs, return_exceptions=True)
        return time.perf_counter() - t0, res
    took, res = asyncio.run(go())
    assert all(isinstance(r, asyncio.CancelledError) for r in res)
    assert took < 1.0, f"halt took {took:.3f}s"


def test_posix_stop_tree_really_stops_a_process_group():
    import subprocess
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **procs.spawn_kwargs())
    assert procs.pid_alive(p.pid)
    t0 = time.monotonic()
    procs.stop_tree(p.pid, grace_s=2)
    p.wait(5)
    assert time.monotonic() - t0 < 3 and not procs.pid_alive(p.pid)


def test_single_instance_lock(tmp_path):
    a, b = procs.InstanceLock(tmp_path / "daemon.lock"), procs.InstanceLock(tmp_path / "daemon.lock")
    assert a.acquire() and not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


# ---------- managed llama.cpp on Windows ----------

@pytest.mark.parametrize("vendor,driver,variant,assets", [
    ("nvidia", 590, "win-cuda-13.1-x64", 2), ("nvidia", 560, "win-cuda-12.4-x64", 2),
    ("amd", None, "win-vulkan-x64", 1), (None, None, "win-cpu-x64", 1)])
def test_windows_build_is_picked_by_gpu(monkeypatch, vendor, driver, variant, assets):
    monkeypatch.setattr(llamacpp.platform, "system", lambda: "Windows")
    monkeypatch.setattr(llamacpp.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(llamacpp, "_nvidia_driver_major", lambda: driver)
    b = llamacpp.pick_build({"gpus": [{"vendor": vendor}] if vendor else []})
    tag = llamacpp.catalog()["llamacpp"]["tag"]
    assert b["variant"] == variant and len(b["assets"]) == assets
    assert b["assets"][0] == f"llama-{tag}-bin-{variant}.zip"


def test_windows_install_verifies_sha256_and_extracts_safely(tmp_path, monkeypatch):
    monkeypatch.setattr(llamacpp, "pick_build", lambda info=None: {"variant": "win-cpu-x64", "why": "CPU build",
                                                                   "assets": ["llama-bX-bin-win-cpu-x64.zip"]})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("llama-server.exe", "MZ")
        z.writestr("ggml.dll", "MZ")
    blob = buf.getvalue()
    import hashlib
    digest = hashlib.sha256(blob).hexdigest()
    seen = {}

    def fake_download(url, dest, job=None, sha256=None, expected=None):
        seen["sha"] = sha256
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
        return dest
    monkeypatch.setattr(llamacpp, "download", fake_download)
    monkeypatch.setattr(llamacpp, "release_digests", lambda tag: {"llama-bX-bin-win-cpu-x64.zip": digest})
    monkeypatch.setattr(llamacpp, "EXE", ".exe")
    monkeypatch.setattr(llamacpp, "devices", lambda b=None: "CPU")
    monkeypatch.setattr(llamacpp.os, "access", lambda p, m: True)
    out = llamacpp.install()
    assert seen["sha"] == digest and out["binary"].endswith("llama-server.exe")
    # no published checksum: refuse rather than run an unverified binary
    monkeypatch.setattr(llamacpp, "release_digests", lambda tag: {})
    with pytest.raises(RuntimeError, match="SHA-256"):
        llamacpp.install()
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../outside.exe", "MZ")
    with pytest.raises(RuntimeError, match="outside"):
        llamacpp._safe_extract(evil, tmp_path / "into")


def test_server_env_uses_path_for_dlls_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "WINDOWS", True)
    env = llamacpp._env(tmp_path / "llama-server.exe")
    assert str(tmp_path) in env["PATH"].split(";")[0]


# ---------- start at login, Start menu, data folder, Claude sign-in ----------

def test_service_install_uses_task_scheduler_then_the_run_key(monkeypatch):
    monkeypatch.setattr(service.platform, "system", lambda: "Windows")
    monkeypatch.setattr(service, "_exe", lambda: r"C:\Users\me\AppData\Local\Programs\Tandem\Tandem.exe")
    runs = []

    class R:
        def __init__(self, code):
            self.returncode, self.stdout, self.stderr = code, "", "Access is denied."
    monkeypatch.setattr(service.subprocess, "run", lambda argv, **k: runs.append(argv) or R(0))
    assert "Task Scheduler" in service.install()
    assert runs[0][:3] == ["schtasks", "/Create", "/F"] and runs[0][-1] == r'"C:\Users\me\AppData\Local\Programs\Tandem\Tandem.exe" up'
    assert "/SC" in runs[0] and "ONLOGON" in runs[0]
    # no rights to schedule a logon task: the per-user Run key, which never needs admin
    reg = {}
    fake_winreg = types.SimpleNamespace(HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=1,
                                        OpenKey=lambda *a: types.SimpleNamespace(__enter__=lambda s: s, __exit__=lambda *x: None),
                                        SetValueEx=lambda k, name, z, t, v: reg.update({name: v}))

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    fake_winreg.OpenKey = lambda *a: Key()
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setattr(service.subprocess, "run", lambda argv, **k: R(1))
    assert "Run key" in service.install()
    assert reg == {"Tandem": r'"C:\Users\me\AppData\Local\Programs\Tandem\Tandem.exe" up'}


def test_start_menu_shortcut_without_extra_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    ran = {}

    def fake_run(argv, env=None, **k):
        ran.update(argv=argv, env=env)
        return types.SimpleNamespace(returncode=0, stderr="")
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)
    msg = desktop.install_launcher()
    assert "Start menu" in msg and ran["argv"][0] == "powershell"
    assert ran["env"]["TANDEM_LNK"].endswith(str(Path("Start Menu") / "Programs" / "Tandem.lnk"))
    assert "WScript.Shell" in ran["argv"][-1] and "$env:TANDEM_TARGET" in ran["argv"][-1]  # paths go in env, not in code


def test_edge_is_the_app_window_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.platform, "system", lambda: "Windows")
    edge = tmp_path / "pf" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.write_text("")
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "pf"))
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(desktop, "_windows_browsers", lambda: [Path(str(tmp_path / "pf")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"])
    assert desktop.app_browser() == ([str(edge)], True)


def test_data_folder_on_windows(monkeypatch, tmp_path):
    monkeypatch.delenv("TANDEM_HOME", raising=False)
    monkeypatch.setattr(config, "_on_windows", lambda: True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert config.home() == tmp_path / "Roaming" / "Tandem"
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path / "mine"))
    assert config.home() == tmp_path / "mine"


def test_anthropic_account_sign_in_is_hidden_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_auth.platform, "system", lambda: "Windows")
    st = claude_auth.status(make_cfg(tmp_path, {}))
    assert st["account"]["available"] is False


def test_frozen_app_finds_its_files_and_starts_its_own_binary(tmp_path, monkeypatch):
    (tmp_path / "tandem" / "web" / "static").mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Tandem.exe"))
    assert resources.path("web", "static") == tmp_path / "tandem" / "web" / "static"
    assert desktop.daemon_argv(7777) == [str(tmp_path / "Tandem.exe"), "up", "--port", "7777"]
    monkeypatch.setenv("APPIMAGE", "/home/me/Tandem.AppImage")
    assert service._exe() == "/home/me/Tandem.AppImage"


def test_sandbox_without_git_says_how_to_fix_it(monkeypatch):
    from tandem import sandbox
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: None)
    with pytest.raises(sandbox.SandboxError, match="Git for Windows"):
        sandbox.create("t1", None)


def test_pin_local_folder_rule_matches_windows_paths(monkeypatch):
    """A '/**' rule must match below the folder whatever the separator and case (the Windows routing eval caught this)."""
    import ntpath
    from tandem import router
    monkeypatch.setattr(router.os, "path", ntpath)  # Windows path rules; pathlib is patched to match
    monkeypatch.setattr(router, "_norm", lambda p: ntpath.normpath(p))
    assert router.path_matches(r"C:\Users\me\Secret\notes", r"C:\Users\me\secret/**")
    assert router.path_matches(r"C:\Users\me\secret", "C:/Users/me/secret/**")
    assert not router.path_matches(r"C:\Users\me\secretive\notes", r"C:\Users\me\secret/**")


def test_an_appimage_starts_its_service_through_the_appimage_file(tmp_path, monkeypatch):
    """The AppImage's mount disappears when the launcher exits: the service must be started from the AppImage
    file itself (its own mount), never from the binary inside the launcher's mount."""
    from tandem import resources
    from tandem.system import desktop
    img = tmp_path / "Tandem-0.2.0-x86_64.AppImage"
    img.write_text("")
    monkeypatch.setattr(resources, "frozen", lambda: True)
    monkeypatch.setenv("APPIMAGE", str(img))
    assert desktop.daemon_argv(7777) == [str(img), "up", "--port", "7777"]
    monkeypatch.delenv("APPIMAGE")
    assert desktop.daemon_argv(7777)[1:] == ["up", "--port", "7777"]  # a frozen folder (Windows) runs its own binary


def test_the_app_opens_its_own_window_when_the_engine_is_there(monkeypatch, tmp_path):
    """`tandem app` opens Tandem's own window (built-in engine), started through this install, not a browser."""
    from tandem.system import desktop, window
    started = []
    monkeypatch.setattr(window, "available", lambda: True)
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **k: started.append(argv))
    monkeypatch.setattr(desktop, "app_browser", lambda: (_ for _ in ()).throw(AssertionError("no browser needed")))
    assert desktop.open_window("http://127.0.0.1:7777/app") == "opened the Tandem window"
    assert started and started[0][-2:] == ["window", "http://127.0.0.1:7777/app"]


def test_without_the_engine_the_app_falls_back_to_a_browser_window(monkeypatch):
    from tandem.system import desktop, window
    started = []
    monkeypatch.setattr(window, "available", lambda: False)
    monkeypatch.setattr(desktop, "app_browser", lambda: (["chromium"], True))
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **k: started.append(argv))
    assert desktop.open_window("http://127.0.0.1:7777/app") == "opened the Tandem window"
    assert started[0][0] == "chromium" and "--app=http://127.0.0.1:7777/app" in started[0]


def test_on_windows_the_window_runs_from_the_windowed_exe(monkeypatch, tmp_path):
    """No console window flashes up: the frozen Windows app opens its window with Tandem.exe, not tandem.com."""
    from tandem import resources
    from tandem.system import desktop
    (tmp_path / "Tandem.exe").write_text("")
    monkeypatch.setattr(resources, "frozen", lambda: True)
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.setattr(desktop.platform, "system", lambda: "Windows")
    monkeypatch.setattr(desktop.sys, "executable", str(tmp_path / "tandem.com"))
    assert desktop.self_argv("window", "u", windowed=True) == [str(tmp_path / "Tandem.exe"), "window", "u"]
    assert desktop.self_argv("up")[0] == str(tmp_path / "tandem.com")


def test_the_window_draws_in_software_on_linux_unless_asked(monkeypatch):
    """Bundled Qt's OpenGL doesn't match every Linux driver (Bazzite: invisible window, GLX abort): software by
    default there; TANDEM_WINDOW_GPU=1 opts back in. Windows keeps GPU drawing."""
    from tandem.system import window
    for k in ("QT_QUICK_BACKEND", "QT_XCB_GL_INTEGRATION", "QTWEBENGINE_CHROMIUM_FLAGS", "TANDEM_WINDOW_GPU"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(window.sys, "platform", "linux")
    window._graphics()
    assert os.environ["QT_QUICK_BACKEND"] == "software" and os.environ["QT_XCB_GL_INTEGRATION"] == "none"
    assert "--disable-gpu" in os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]
    for k in ("QT_QUICK_BACKEND", "QT_XCB_GL_INTEGRATION", "QTWEBENGINE_CHROMIUM_FLAGS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TANDEM_WINDOW_GPU", "1")
    window._graphics()
    assert "QT_QUICK_BACKEND" not in os.environ and "--disable-gpu" not in os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    monkeypatch.delenv("TANDEM_WINDOW_GPU")
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.delenv("QTWEBENGINE_CHROMIUM_FLAGS", raising=False)
    window._graphics()
    assert "--disable-gpu" not in os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")


def test_in_a_flatpak_services_start_through_flatpak_run_and_the_menu_entry_is_already_there(monkeypatch):
    from tandem.system import desktop, service
    monkeypatch.setenv("FLATPAK_ID", "io.github.kaorii_ako.Tandem")
    assert service._exe() == "/usr/bin/flatpak run io.github.kaorii_ako.Tandem"
    assert "already in your app menu" in desktop.install_launcher()


def test_a_downloaded_appimage_adds_itself_to_the_app_menu_on_first_run(tmp_path, monkeypatch):
    """No terminal needed: the first double-click puts Tandem in the app menu (and again if the file moved)."""
    from types import SimpleNamespace
    from tandem import cli
    from tandem.system import desktop
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPIMAGE", str(tmp_path / "Tandem.AppImage"))
    monkeypatch.setenv("TANDEM_NO_WINDOW", "1")
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    monkeypatch.setattr(desktop, "ensure_daemon", lambda port: True)
    monkeypatch.setattr(desktop, "tandem_cmd", lambda: str(tmp_path / "Tandem.AppImage"))
    monkeypatch.setattr(desktop.platform, "system", lambda: "Linux")
    assert cli.cmd_app(SimpleNamespace(port=7777, install=False, open=False)) == 0
    entry = tmp_path / ".local/share/applications/tandem.desktop"
    assert entry.exists() and "Tandem.AppImage app" in entry.read_text()
