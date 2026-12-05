"""Tandem as a desktop app: its own window (system/window.py: a native window with a built-in Chromium engine)
and an entry in your application menu. Without that engine (from source, no `[desktop]` extra) it uses a
Chromium-family browser's app window, then your default browser."""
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

from .. import resources
from .procs import spawn_kwargs

ICON = resources.path("web", "static", "icon.svg")
BINARIES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "brave",
            "microsoft-edge", "microsoft-edge-stable", "vivaldi"]
FLATPAKS = ["com.google.Chrome", "org.chromium.Chromium", "com.brave.Browser", "com.microsoft.Edge", "io.github.ungoogled_software.ungoogled_chromium"]
MAC_APPS = ["Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge", "Vivaldi"]


def _windows_browsers() -> list[Path]:
    """Edge first: Windows always has it. Then Chrome and Brave, per-machine and per-user installs."""
    import os
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
           r"BraveSoftware\Brave-Browser\Application\brave.exe"]
    return [Path(r) / p for p in rel for r in roots if r]


def app_browser() -> tuple[list[str], bool] | None:
    """(argv prefix, can_use_own_profile) for the first Chromium-family browser found."""
    if platform.system() == "Windows":
        for p in _windows_browsers():
            if p.exists():
                return [str(p)], True
        return None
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


def _token() -> str:
    try:
        return (home() / "token").read_text().strip()
    except OSError:
        return ""


def up(port: int) -> bool:
    try:
        return httpx.get(daemon_url(port) + "/api/onboarding/state", headers={"X-Tandem-Token": _token()},
                         timeout=1).status_code in (200, 401)
    except httpx.HTTPError:
        return False


def service_version(port: int) -> str | None:
    try:
        r = httpx.get(daemon_url(port) + "/api/status", headers={"X-Tandem-Token": _token()}, timeout=2)
        return r.json().get("version") if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def signed_url(port: int, path: str = "/") -> str:
    """A one-time link to `path` that signs the window or browser in, so the token never sits in a URL."""
    try:
        r = httpx.post(daemon_url(port) + "/api/local/link", headers={"X-Tandem-Token": _token()}, json={},
                       timeout=5)
        r.raise_for_status()
        from urllib.parse import quote
        return daemon_url(port) + r.json()["path"] + "&next=" + quote(path)
    except (httpx.HTTPError, KeyError, ValueError):
        return daemon_url(port) + path  # public mode (sign-in page) or an older service


def self_argv(*args: str, windowed: bool = False) -> list[str]:
    """How to run this install of Tandem with `args`: the AppImage file, the frozen app's binary, or this
    Python. `windowed` picks Tandem.exe over the console tandem.com on Windows, so no console flashes up.
    In the Flatpak it is the installed build in a sandbox of its own: after an update this sandbox still holds
    the old files, and `flatpak run` started from the host doesn't inherit Tandem's settings, so they are passed."""
    import os
    if os.environ.get("FLATPAK_ID"):
        env = {k: v for k, v in os.environ.items() if k.startswith(("TANDEM_", "QT_"))} | {"TANDEM_HOME": str(home())}
        return ["flatpak-spawn", "--host", "flatpak", "run", *(f"--env={k}={v}" for k, v in env.items()),
                os.environ["FLATPAK_ID"], *args]
    appimage = os.environ.get("APPIMAGE")
    if resources.frozen() and appimage and os.path.isfile(appimage):
        return [appimage, *args]
    if resources.frozen():
        exe = Path(sys.executable)
        if windowed and platform.system() == "Windows" and exe.with_name("Tandem.exe").exists():
            exe = exe.with_name("Tandem.exe")
        return [str(exe), *args]
    return [sys.executable, "-m", "tandem.cli", *args]


def daemon_argv(port: int) -> list[str]:
    """How to start `tandem up` from this install. From an AppImage this runs the AppImage file again, never the
    binary inside it: the mount it runs from (/tmp/.mount_*) goes away as soon as the program that opened it exits,
    and a service started from it would lose its own files ("Internal Server Error" on a page it hadn't read)."""
    return self_argv("up", "--port", str(port))


def ensure_daemon(port: int) -> bool:
    """Start `tandem up` in the background if nothing is listening yet. A second launch just finds it running
    (and `up` itself refuses to start twice: it holds a lock in the data folder)."""
    if up(port):
        return True
    home().mkdir(mode=0o700, parents=True, exist_ok=True)  # a fresh install has no data folder yet
    log = open(home() / "tandem.log", "a")  # noqa: SIM115 (the child owns it)
    subprocess.Popen(daemon_argv(port), stdout=log, stderr=log, stdin=subprocess.DEVNULL, **spawn_kwargs(detached=True))
    for _ in range(60):
        time.sleep(0.5)
        if up(port):
            return True
    return False


def open_window(url: str) -> str:
    """Tandem's own window (built-in engine) when it is here; else a Chromium-family browser's app window."""
    from . import window
    if window.available() and not os.environ.get("TANDEM_BROWSER_WINDOW"):
        subprocess.Popen(self_argv("window", url, windowed=True), stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **spawn_kwargs(detached=True))
        return "opened the Tandem window"
    found = app_browser()
    if not found:
        webbrowser.open(url)
        return "opened in your default browser (install Chrome, Chromium, Brave or Edge for an app window)"
    argv, own_profile = found
    args = [f"--app={url}", "--window-size=1320,880", "--no-first-run", "--no-default-browser-check", "--class=Tandem"]
    if own_profile:
        args.append(f"--user-data-dir={home() / 'app-profile'}")
    subprocess.Popen(argv + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     **spawn_kwargs(detached=True))
    return "opened the Tandem window"


def tandem_cmd() -> str:
    from .service import _exe
    return _exe()


def start_menu_dir() -> Path:
    import os
    return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "Microsoft" / "Windows" / \
        "Start Menu" / "Programs"


def _install_windows() -> str:
    """A Start menu shortcut (.lnk) made with Windows' own scripting host: no extra dependencies."""
    lnk = start_menu_dir() / "Tandem.lnk"
    if lnk.exists() and resources.frozen():
        return f"the installer already added Tandem to the Start menu ({lnk})"
    lnk.parent.mkdir(parents=True, exist_ok=True)
    exe = tandem_cmd()
    target, arguments = (exe, "") if resources.frozen() else (sys.executable, "-m tandem.cli app")
    ico = Path(sys.executable).with_name("tandem.ico")
    ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:TANDEM_LNK); "
          "$s.TargetPath = $env:TANDEM_TARGET; $s.Arguments = $env:TANDEM_ARGS; "
          "$s.Description = 'Local models do the legwork. Claude steps in when it matters.'; "
          "if (Test-Path $env:TANDEM_ICO) { $s.IconLocation = $env:TANDEM_ICO }; $s.Save()")
    import os
    env = {**os.environ, "TANDEM_LNK": str(lnk), "TANDEM_TARGET": target, "TANDEM_ARGS": arguments, "TANDEM_ICO": str(ico)}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"could not create the Start menu shortcut: {r.stderr.strip()[:300]}")
    return f"added Tandem to the Start menu ({lnk})"


def install_launcher() -> str:
    if os.environ.get("FLATPAK_ID"):
        return "Tandem is installed as a Flatpak: it is already in your app menu"
    if platform.system() == "Windows":
        return _install_windows()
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
