"""Run `tandem up` in the background at login: a systemd user unit on Linux, a launchd agent on macOS, and a
per-user Task Scheduler task on Windows (falling back to the per-user Run key if scheduling is not allowed)."""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

UNIT = Path("~/.config/systemd/user/tandem.service").expanduser()
PLIST = Path("~/Library/LaunchAgents/ai.tandem.daemon.plist").expanduser()


TASK = "Tandem"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _exe() -> str:
    """The `tandem` of this install (its venv), not whichever one is first on PATH; menus and services have no venv."""
    from pathlib import Path
    from .. import resources
    import os
    if os.environ.get("FLATPAK_ID"):  # inside the sandbox: systemd and Task Scheduler start it from the host
        return f"/usr/bin/flatpak run {os.environ['FLATPAK_ID']}"
    if resources.frozen():
        if os.environ.get("APPIMAGE"):  # the AppImage file itself, not its temporary mount
            return os.environ["APPIMAGE"]
        if platform.system() == "Windows":  # the windowed Tandem.exe: starts the daemon without a console
            return str(Path(sys.executable).with_name("Tandem.exe"))
        return sys.executable
    here = Path(sys.executable).parent / ("tandem.exe" if platform.system() == "Windows" else "tandem")
    if here.exists():
        return str(here)
    return shutil.which("tandem") or f"{sys.executable} -m tandem.cli"


def _win_cmd() -> str:
    exe = _exe()
    return f'"{exe}" up' if " -m " not in exe else f"{exe} up"


def install() -> str:
    if platform.system() == "Windows":
        r = subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "ONLOGON", "/RL", "LIMITED",
                            "/TR", _win_cmd()], capture_output=True, text=True)
        if r.returncode == 0:
            return "Tandem starts when you sign in to Windows (Task Scheduler task \"Tandem\")"
        import winreg  # scheduling a logon task can need admin rights; the per-user Run key never does
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, TASK, 0, winreg.REG_SZ, _win_cmd())
        return "Tandem starts when you sign in to Windows (per-user Run key; Task Scheduler said: " \
               f"{(r.stderr or r.stdout).strip()[:120]})"
    if platform.system() == "Darwin":
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"<string>{a}</string>" for a in _exe().split() + ["up"])
        PLIST.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>ai.tandem.daemon</string>
<key>ProgramArguments</key><array>{args}</array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>/tmp/tandem.log</string><key>StandardErrorPath</key><string>/tmp/tandem.log</string>
</dict></plist>
""")
        subprocess.run(["launchctl", "load", "-w", str(PLIST)], check=False)
        return f"installed {PLIST}; Tandem starts at login (http://127.0.0.1:7777)"
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    UNIT.write_text(f"""[Unit]
Description=Tandem local agent workspace
After=network-online.target

[Service]
ExecStart={_exe()} up
Restart=on-failure
RestartSec=5
KillSignal=SIGINT
TimeoutStopSec=20

[Install]
WantedBy=default.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", "tandem.service"], check=False)
    return f"installed {UNIT}; Tandem starts at login (http://127.0.0.1:7777). Logs: journalctl --user -u tandem"


def uninstall() -> str:
    if platform.system() == "Windows":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True)
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, TASK)
        except OSError:
            pass
        return "Tandem no longer starts at sign-in"
    if platform.system() == "Darwin":
        subprocess.run(["launchctl", "unload", "-w", str(PLIST)], check=False)
        PLIST.unlink(missing_ok=True)
        return "removed the launchd agent"
    subprocess.run(["systemctl", "--user", "disable", "--now", "tandem.service"], check=False)
    UNIT.unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    return "removed the systemd user service"


def status() -> str:
    if platform.system() == "Windows":
        r = subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True, text=True)
        if r.returncode == 0:
            return "installed (Task Scheduler)"
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, TASK)
            return "installed (Run key)"
        except OSError:
            return "not installed (tandem service install)"
    if platform.system() == "Darwin":
        return "installed" if PLIST.exists() else "not installed"
    if not UNIT.exists():
        return "not installed (tandem service install)"
    r = subprocess.run(["systemctl", "--user", "is-active", "tandem.service"], capture_output=True, text=True)
    return f"installed, {r.stdout.strip()}"
