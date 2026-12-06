"""The app window's tray icon (StatusNotifierItem on Linux) and native notifications for approvals and finished tasks."""
from __future__ import annotations

import threading

import httpx


def summary(s: dict | None) -> str:
    if not s:
        return "Tandem isn't running"
    if s.get("killed"):
        return "Stopped (kill switch on)"
    n = s.get("running") or 0
    return f"{n} agent{'s' if n != 1 else ''} working" if n else "Idle"


def news(prev: dict | None, cur: dict | None) -> list[tuple[str, str, str]]:
    """What changed since the last look, as (title, body, where to open). Nothing on the first look or in quiet hours."""
    if not prev or not cur or cur.get("quiet"):
        return []
    out = []
    a, b = prev.get("approvals") or 0, cur.get("approvals") or 0
    if b > a:
        out.append(("Tandem needs your OK", f"{b} approval{'s' if b != 1 else ''} waiting", "#activity"))
    pc, cc = prev.get("counts") or {}, cur.get("counts") or {}
    for status, title in (("done", "Task finished"), ("failed", "Task failed"), ("held_for_claude", "Task needs Claude")):
        d = (cc.get(status) or 0) - (pc.get(status) or 0)
        if d > 0:
            out.append((title, f"{d} task{'s' if d != 1 else ''}" if d > 1 else "Open Tandem to see it", "#activity"))
    return out


def setup(app, win, port: int, token, open_path):
    """Add the tray icon when the desktop has one. Returns it, or None (then closing the window quits as before)."""
    from PySide6.QtCore import QObject, QTimer, Signal
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QMenu, QSystemTrayIcon

    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    base = f"http://127.0.0.1:{port}"
    tray = QSystemTrayIcon(win.windowIcon(), app)
    tray.setToolTip("Tandem")
    menu = QMenu()
    line = QAction("Tandem", menu, enabled=False)
    asks = QAction("", menu, visible=False)
    menu.addAction(line)
    menu.addAction(asks)
    menu.addSeparator()
    show = QAction("Open Tandem", menu)
    stop = QAction("Stop all agents", menu)
    quit_ = QAction("Quit Tandem", menu)
    for a in (show, stop):
        menu.addAction(a)
    menu.addSeparator()
    menu.addAction(quit_)
    tray.setContextMenu(menu)

    def post(path: str):
        try:
            httpx.post(base + path, headers={"X-Tandem-Token": token()}, json={}, timeout=5)
        except httpx.HTTPError:
            pass

    show.triggered.connect(lambda: open_path(""))
    asks.triggered.connect(lambda: open_path("#activity"))
    stop.triggered.connect(lambda: threading.Thread(target=post, args=("/api/kill",), daemon=True).start())

    def quit_all():
        post("/api/quit")
        app.quit()
    quit_.triggered.connect(quit_all)
    tray.activated.connect(lambda why: open_path("") if why == QSystemTrayIcon.ActivationReason.Trigger else None)
    where = {"path": ""}
    tray.messageClicked.connect(lambda: open_path(where["path"]))

    class Bridge(QObject):
        got = Signal(object)

    bridge = Bridge(tray)
    seen = {"last": None}

    def show_status(s):
        line.setText(summary(s))
        n = (s or {}).get("approvals") or 0
        asks.setText(f"{n} need{'s' if n == 1 else ''} your OK")
        asks.setVisible(bool(n))
        stop.setEnabled(bool(s) and not s.get("killed"))
        tray.setToolTip(f"Tandem: {summary(s).lower()}" + (f", {n} waiting" if n else ""))
        for title, body, path in news(seen["last"], s):
            where["path"] = path
            tray.showMessage(title, body, win.windowIcon(), 8000)
        if s:
            seen["last"] = s

    bridge.got.connect(show_status)

    def poll():
        def go():
            try:
                r = httpx.get(base + "/api/status", headers={"X-Tandem-Token": token()}, timeout=3)
                bridge.got.emit(r.json() if r.status_code == 200 else None)
            except (httpx.HTTPError, ValueError):
                bridge.got.emit(None)
        threading.Thread(target=go, daemon=True).start()

    timer = QTimer(tray)
    timer.timeout.connect(poll)
    timer.start(5000)
    poll()
    tray.show()
    app.setQuitOnLastWindowClosed(False)  # closing the window leaves the tray (and the agents) running
    return tray
