"""Tandem as a desktop app: its own window (a chromeless app window of a Chromium-family browser you
already have) and an entry in your application menu. Falls back to your default browser."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import httpx

from ..config import home

ICON = Path(__file__).resolve().parent.parent / "web" / "static" / "icon.svg"
BINARIES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "brave",
            "microsoft-edge", "microsoft-edge-stable", "vivaldi"]
FLATPAKS = ["com.google.Chrome", "org.chromium.Chromium", "com.brave.Browser", "com.microsoft.Edge", "io.github.ungoogled_software.ungoogled_chromium"]
MAC_APPS = ["Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge", "Vivaldi"]


def app_browser() -> tuple[list[str], bool] | None:
    """(argv prefix, can_use_own_profile) for the first Chromium-family browser found."""
    if platform.system() == "Darwin":
        for name in MAC_APPS:
            p = Path(f"/Applications/{name}.app/Contents/MacOS/{name}")
            if p.exists():
                return [str(p)], True
        return None
    for b in BINARIES:
        if shutil.which(b):
            return [shutil.which(b)], True
    if shutil.which("flatpak"):
        for app in FLATPAKS:
            if subprocess.run(["flatpak", "info", app], capture_output=True).returncode == 0:
                return ["flatpak", "run", app], False  # sandboxed: keep its own profile location
    return None


def daemon_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def up(port: int) -> bool:
    try:
        return httpx.get(daemon_url(port) + "/api/onboarding/state", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


def ensure_daemon(port: int) -> bool:
    """Start `tandem up` in the background if nothing is listening yet."""
    if up(port):
        return True
    home().mkdir(mode=0o700, parents=True, exist_ok=True)  # a fresh install has no ~/.tandem yet
    log = open(home() / "tandem.log", "a")  # noqa: SIM115 (the child owns it)
    # An AppImage unmounts when the process that opened it exits, so the daemon re-runs the image itself
    cmd = [os.environ["APPIMAGE"]] if os.environ.get("APPIMAGE") else [sys.executable, "-m", "tandem.cli"]
    subprocess.Popen([*cmd, "up", "--port", str(port)], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        time.sleep(0.5)
        if up(port):
            return True
    return False


def open_window(url: str) -> str:
    found = app_browser()
    if not found:
        webbrowser.open(url)
        return "opened in your default browser (install Chrome, Chromium, Brave or Edge for an app window)"
    argv, own_profile = found
    args = [f"--app={url}", "--window-size=1320,880", "--no-first-run", "--no-default-browser-check", "--class=Tandem"]
    if own_profile:
        args.append(f"--user-data-dir={home() / 'app-profile'}")
    subprocess.Popen(argv + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     start_new_session=True)
    return "opened the Tandem window"


def tandem_cmd() -> str:
    from .service import _exe
    return _exe()


def install_launcher() -> str:
    if platform.system() == "Darwin":
        app = Path("~/Applications/Tandem.app").expanduser()
        (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
        exe = app / "Contents" / "MacOS" / "Tandem"
        exe.write_text(f"#!/bin/sh\nexec {tandem_cmd()} app\n")
        exe.chmod(0o755)
        (app / "Contents" / "Info.plist").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
            "<key>CFBundleName</key><string>Tandem</string><key>CFBundleExecutable</key><string>Tandem</string>"
            "<key>CFBundleIdentifier</key><string>ai.tandem.app</string><key>CFBundlePackageType</key><string>APPL</string>"
            "</dict></plist>\n")
        return f"installed {app}"
    icon_dir = Path("~/.local/share/icons/hicolor/scalable/apps").expanduser()
    icon_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ICON, icon_dir / "tandem.svg")
    entry = Path("~/.local/share/applications/tandem.desktop").expanduser()
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(f"""[Desktop Entry]
Type=Application
Name=Tandem
GenericName=Agent workspace
Comment=Local models do the legwork. Claude steps in when it matters.
Exec={tandem_cmd()} app
Icon={icon_dir / 'tandem.svg'}
Terminal=false
Categories=Development;Utility;
Keywords=AI;agent;local;llm;
StartupWMClass=Tandem
""")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(entry.parent)], capture_output=True)
    return f"added Tandem to your app menu ({entry})"
