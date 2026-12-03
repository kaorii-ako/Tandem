"""Tandem's own app window: a native window (Qt) with a built-in Chromium engine (QtWebEngine), the way Discord
or Slack ship theirs. No address bar, no tabs, its own icon in the taskbar and dock, and nothing to install
besides Tandem.

The window only shows the app; the background service (`tandem up`) keeps agents running when it is closed.
One window per data folder: opening Tandem again brings the existing window to the front. Links to anything
other than Tandem itself open in your normal browser.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import httpx

from ..config import home
from .. import resources

LOCAL_HOSTS = {"127.0.0.1", "localhost"}
log = logging.getLogger(__name__)


def available() -> bool:
    """Is the built-in engine here? (Always in the packaged app; optional when running from source.)"""
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 (missing package, or a Qt library the system lacks)
        return False


def _server_name() -> str:
    return "tandem-window-" + hashlib.sha256(str(home().resolve()).encode()).hexdigest()[:16]


def _graphics() -> None:
    """How the window draws. On Linux it draws in software by default: the OpenGL the bundled Qt finds there
    does not match every system's drivers (on Bazzite the window stayed invisible on Wayland and X11 aborted
    with "Could not initialize GLX"). A chat window draws text and cards, so the CPU cost is small, and this
    only concerns the window: local models (llama.cpp) are a separate program that uses the GPU as before.
    TANDEM_WINDOW_GPU=1 turns GPU drawing back on."""
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if sys.platform.startswith("linux") and os.environ.get("TANDEM_WINDOW_GPU") != "1":
        os.environ.setdefault("QT_QUICK_BACKEND", "software")
        os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")  # X11: no GLX probe, so no abort
        if "--disable-gpu" not in flags:
            flags += " --disable-gpu"
    if hasattr(os, "geteuid") and os.geteuid() == 0 and "--no-sandbox" not in flags:
        flags += " --no-sandbox"  # Chromium refuses to sandbox as root (containers, CI); never the case for a user
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags.strip()


def run(url: str, selftest: bool = False) -> int:
    """Open the window on `url` and run until it closes. With `selftest`, load the page, check it, save a
    screenshot in the data folder, print a JSON line and exit (0 when the page loaded)."""
    _graphics()
    from PySide6.QtCore import QObject, QSettings, QTimer, QUrl, Signal, Slot
    from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox

    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("Tandem")
    app.setApplicationDisplayName("Tandem")
    app.setOrganizationName("Tandem")
    # matches the installed .desktop file (tandem.desktop, or the Flatpak's app ID), so docks show Tandem's icon
    app.setDesktopFileName(os.environ.get("FLATPAK_ID") or "tandem")
    icon = QIcon(str(resources.path("web", "static", "icon.svg")))
    app.setWindowIcon(icon)

    # one window per data folder: a second launch hands over its URL and exits
    name = _server_name()
    if not selftest:
        probe = QLocalSocket()
        probe.connectToServer(name)
        if probe.waitForConnected(300):
            probe.write(url.encode())
            probe.flush()
            probe.waitForBytesWritten(300)
            probe.disconnectFromServer()
            return 0
        QLocalServer.removeServer(name)  # a stale socket from a crash

    def external(u: QUrl) -> bool:
        return u.scheme() in ("http", "https", "mailto") and u.host() not in LOCAL_HOSTS

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, u, kind, main_frame):  # noqa: N802 (Qt override)
            if external(u):
                QDesktopServices.openUrl(u)  # GitHub, Gmail, a pull request: your normal browser
                return False
            return super().acceptNavigationRequest(u, kind, main_frame)

        def createWindow(self, kind):  # noqa: N802 (target=_blank / window.open)
            return Popup(self.profile(), self)

    class Popup(QWebEnginePage):
        """A page for links that ask for a new window: it hands the URL to the browser and goes away."""
        def acceptNavigationRequest(self, u, kind, main_frame):  # noqa: N802
            if u.isValid() and not u.isEmpty():
                QDesktopServices.openUrl(u) if external(u) else view.load(u)
                self.deleteLater()
            return False

    data = home() / "app-window"
    data.mkdir(parents=True, exist_ok=True)
    profile = QWebEngineProfile("tandem", app)
    profile.setPersistentStoragePath(str(data / "storage"))  # theme and other small preferences survive restarts
    profile.setCachePath(str(data / "cache"))
    profile.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
    profile.downloadRequested.connect(lambda d: d.accept())  # into your Downloads folder

    win = QMainWindow()
    win.setWindowTitle("Tandem")
    win.setWindowIcon(icon)
    win.setMinimumSize(380, 520)
    view = QWebEngineView(win)
    page = Page(profile, view)
    view.setPage(page)
    win.setCentralWidget(view)
    page.titleChanged.connect(lambda t: win.setWindowTitle(t or "Tandem"))

    settings = QSettings(str(data / "window.ini"), QSettings.Format.IniFormat)
    if not selftest and settings.value("geometry"):
        win.restoreGeometry(settings.value("geometry"))
    else:
        win.resize(1320, 880)

    def remember():
        if not selftest:
            settings.setValue("geometry", win.saveGeometry())

    app.aboutToQuit.connect(remember)
    QShortcut(QKeySequence("Ctrl+R"), win, activated=view.reload)
    QShortcut(QKeySequence("F5"), win, activated=view.reload)
    QShortcut(QKeySequence("Ctrl+Q"), win, activated=win.close)
    QShortcut(QKeySequence("Ctrl+="), win, activated=lambda: view.setZoomFactor(min(view.zoomFactor() + 0.1, 3)))
    QShortcut(QKeySequence("Ctrl+-"), win, activated=lambda: view.setZoomFactor(max(view.zoomFactor() - 0.1, 0.5)))
    QShortcut(QKeySequence("Ctrl+0"), win, activated=lambda: view.setZoomFactor(1.0))

    if not selftest:
        server = QLocalServer(app)
        server.listen(name)

        def bring_to_front():
            conn = server.nextPendingConnection()
            conn.waitForReadyRead(300)
            asked = bytes(conn.readAll()).decode(errors="replace").strip()
            if asked and QUrl(asked).host() in LOCAL_HOSTS and (view.url().path() in ("", "/") or failures["n"]):
                view.load(QUrl(asked))  # also when the window was showing an error
            win.showNormal() if win.isMinimized() else win.show()
            win.raise_()
            win.activateWindow()

        server.newConnection.connect(bring_to_front)

    # The service can be missing (stopped, restarting, an old copy still holding the port when this one opened).
    # A page that fails to load retries every 2 s, and the service is started again if nothing answers.
    failures = {"n": 0, "starting": False}

    def start_service():
        if failures["starting"]:
            return
        failures["starting"] = True
        import threading

        def go():
            try:
                from . import desktop
                desktop.ensure_daemon(QUrl(url).port() or 7777)
            finally:
                failures["starting"] = False
        threading.Thread(target=go, daemon=True).start()

    def after_load(ok: bool):
        if ok or selftest:
            failures["n"] = 0
            return
        failures["n"] += 1
        if failures["n"] in (2, 10, 30):
            start_service()
        QTimer.singleShot(2000, view.reload)

    page.loadFinished.connect(after_load)

    # ...and a quiet check every 5 s while the window is open: if the service went away under a loaded page,
    # start it again and reload once it answers.
    health = {"down": False}

    class Bridge(QObject):
        back = Signal()  # emitted from the checking thread; Qt runs the reload on the window's thread
        update_ready = Signal(str)
        prepare_restart = Signal(object)
        restart_failed = Signal(str)
        schedule_update_check = Signal()

        def __init__(self, parent=None):
            super().__init__(parent)
            self.on_update = None
            self.on_prepare_restart = None
            self.on_restart_failed = None
            self.on_schedule_update_check = None

        @Slot(str)
        def present_update(self, version):
            if self.on_update:
                self.on_update(version)

        @Slot(object)
        def release_window(self, released):
            if self.on_prepare_restart:
                self.on_prepare_restart(released)

        @Slot(str)
        def show_restart_error(self, message):
            if self.on_restart_failed:
                self.on_restart_failed(message)

        @Slot()
        def schedule_next_check(self):
            if self.on_schedule_update_check:
                self.on_schedule_update_check()

    bridge = Bridge(win)
    bridge.back.connect(view.reload)

    def check():
        import threading

        def go():
            from . import desktop
            port = QUrl(url).port() or 7777
            if desktop.up(port):
                if health["down"]:
                    health["down"] = False
                    bridge.back.emit()  # back: show the live app again
                return
            health["down"] = True
            start_service()
        threading.Thread(target=go, daemon=True).start()

    if not selftest:
        beat = QTimer(win)
        beat.timeout.connect(check)
        beat.start(5000)

        from .updater import appimage_update_supported, check_and_install
        appimage = os.environ.get("APPIMAGE")
        if appimage_update_supported(appimage):
            update_timer = QTimer(win)
            update_timer.setSingleShot(True)

            def offer_update(version: str):
                answer = QMessageBox.question(
                    win, "Tandem update ready",
                    f"Tandem {version} has been downloaded and installed. Restart now to finish updating? "
                    "Running tasks will be requeued when Tandem starts again.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if answer != QMessageBox.StandardButton.Yes:
                    return

                from threading import Event, Thread
                from . import desktop

                def restart():
                    port = QUrl(url).port() or 7777
                    token_file = home() / "token"
                    try:
                        import httpx
                        if token_file.exists():
                            response = httpx.post(f"http://127.0.0.1:{port}/api/quit",
                                                  headers={"X-Tandem-Token": token_file.read_text().strip()},
                                                  json={}, timeout=5)
                            response.raise_for_status()
                        for _ in range(60):
                            if not desktop.up(port):
                                break
                            import time
                            time.sleep(0.25)
                        else:
                            raise RuntimeError("Tandem's background service did not stop in time")
                    except Exception as e:
                        bridge.restart_failed.emit(str(e)[:250])
                        return

                    released = Event()
                    bridge.prepare_restart.emit(released)
                    if not released.wait(5):
                        bridge.restart_failed.emit("The app window could not prepare for restart")
                        return
                    from .procs import spawn_kwargs
                    subprocess.Popen(desktop.self_argv("app"), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     **spawn_kwargs(detached=True))

                Thread(target=restart, name="tandem-update-restart", daemon=False).start()

            def prepare_restart(released):
                server.close()
                QLocalServer.removeServer(name)
                win.close()
                released.set()

            bridge.on_update = offer_update
            bridge.on_prepare_restart = prepare_restart
            bridge.on_restart_failed = lambda message: QMessageBox.warning(
                    win, "Restart unavailable",
                    f"The update is installed, but Tandem could not restart automatically: {message}\n"
                    "Close Tandem and open it again to use the update.")
            bridge.on_schedule_update_check = lambda: update_timer.start(6 * 60 * 60 * 1000)
            bridge.update_ready.connect(bridge.present_update)
            bridge.prepare_restart.connect(bridge.release_window)
            bridge.restart_failed.connect(bridge.show_restart_error)
            bridge.schedule_update_check.connect(bridge.schedule_next_check)

            def check_update():
                def download():
                    try:
                        updated = check_and_install(appimage, resources.version())
                        if updated:
                            bridge.update_ready.emit(updated)
                            return
                    except (httpx.HTTPError, ValueError, OSError, subprocess.SubprocessError) as e:
                        log.warning("AppImage update check failed (%s): %s", type(e).__name__, e)
                    bridge.schedule_update_check.emit()
                from threading import Thread
                Thread(target=download, name="tandem-appimage-update", daemon=True).start()

            update_timer.timeout.connect(check_update)
            update_timer.start(20_000)

    result = {"ok": False}
    if selftest:
        def loaded(ok: bool):
            if result.get("done"):
                return
            def finish():
                result.update(done=True, ok=ok, title=page.title(), url=view.url().toString())
                shot = home() / "window-selftest.png"
                view.grab().save(str(shot))
                result["screenshot"] = str(shot)
                print(json.dumps(result), flush=True)
                app.exit(0 if ok and page.title() else 1)
            QTimer.singleShot(1500, finish)  # let the app's scripts draw before the screenshot
        page.loadFinished.connect(loaded)

        def timeout():
            if not result.get("done"):
                print(json.dumps({"ok": False, "error": "page did not load in 60 s", "url": url}), flush=True)
                app.exit(1)
        QTimer.singleShot(60000, timeout)

    view.load(QUrl(url))
    win.show()
    return app.exec()
