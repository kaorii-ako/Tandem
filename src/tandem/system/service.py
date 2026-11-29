"""Run `tandem up` in the background at login: a systemd user unit on Linux, a launchd agent on macOS."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

UNIT = Path("~/.config/systemd/user/tandem.service").expanduser()
PLIST = Path("~/Library/LaunchAgents/ai.tandem.daemon.plist").expanduser()


def _exe() -> str:
    """The `tandem` of this install (its venv), not whichever one is first on PATH; menus and services have no venv."""
    if os.environ.get("APPIMAGE"):  # inside an AppImage: the image file itself is the stable command
        return os.environ["APPIMAGE"]
    here = Path(sys.executable).parent / "tandem"
    if here.exists():
        return str(here)
    return shutil.which("tandem") or f"{sys.executable} -m tandem.cli"


def install() -> str:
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
    if platform.system() == "Darwin":
        subprocess.run(["launchctl", "unload", "-w", str(PLIST)], check=False)
        PLIST.unlink(missing_ok=True)
        return "removed the launchd agent"
    subprocess.run(["systemctl", "--user", "disable", "--now", "tandem.service"], check=False)
    UNIT.unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    return "removed the systemd user service"


def status() -> str:
    if platform.system() == "Darwin":
        return "installed" if PLIST.exists() else "not installed"
    if not UNIT.exists():
        return "not installed (tandem service install)"
    r = subprocess.run(["systemctl", "--user", "is-active", "tandem.service"], capture_output=True, text=True)
    return f"installed, {r.stdout.strip()}"
