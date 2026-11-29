"""Desktop control: screenshots, mouse and keyboard. Off until turned on in Settings; every action is an
external side effect, so each one waits in the approval queue for a human yes."""
from __future__ import annotations

import asyncio
import os
import shutil
import struct
import time
from pathlib import Path

from .registry import Env, Tool
from ..config import home as tandem_home

KEYS = {**{c: k for c, k in zip("qwertyuiop", range(16, 26))}, **{c: k for c, k in zip("asdfghjkl", range(30, 39))},
        **{c: k for c, k in zip("zxcvbnm", range(44, 51))}, **{str(d): d + 1 for d in range(1, 10)}, "0": 11,
        **{f"f{n}": 58 + n for n in range(1, 11)}, "f11": 87, "f12": 88,
        "esc": 1, "escape": 1, "backspace": 14, "tab": 15, "enter": 28, "return": 28, "space": 57, "ctrl": 29,
        "control": 29, "shift": 42, "alt": 56, "super": 125, "meta": 125, "win": 125, "up": 103, "down": 108,
        "left": 105, "right": 106, "home": 102, "end": 107, "pageup": 104, "pagedown": 109, "delete": 111,
        "insert": 110, "minus": 12, "equal": 13, "comma": 51, "period": 52, "slash": 53}
BUTTONS = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}

# System python has PyGObject; asking the desktop portal works on GNOME and KDE under Wayland without a prompt.
PORTAL_SHOT = r'''
import sys
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION); loop = GLib.MainLoop(); out = {}
tok = "tandem%d" % __import__("os").getpid()
path = "/org/freedesktop/portal/desktop/request/%s/%s" % (bus.get_unique_name()[1:].replace(".", "_"), tok)
def done(c, s, p, i, sig, params, _):
    code, res = params.unpack(); out["uri"] = res.get("uri") if code == 0 else "code %d" % code; loop.quit()
bus.signal_subscribe("org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response", path, None, 0, done, None)
bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Screenshot",
              "Screenshot", GLib.Variant("(sa{sv})", ("", {"handle_token": GLib.Variant("s", tok),
              "interactive": GLib.Variant("b", False)})), None, 0, -1, None)
GLib.timeout_add_seconds(110, loop.quit); loop.run()  # GNOME asks the person once; give them time to answer
print(out.get("uri") or "timeout", end="")
'''


def key_codes(combo: str) -> list[int]:
    """'ctrl+shift+t' -> linux input key codes, modifiers first."""
    names = [k.strip().lower() for k in combo.split("+") if k.strip()]
    bad = [k for k in names if k not in KEYS]
    if not names or bad:
        raise ValueError(f"unknown key {', '.join(bad) or combo!r}; use names like ctrl+s, enter, alt+tab, f5")
    return [KEYS[k] for k in names]


def key_args(combo: str) -> list[str]:
    codes = key_codes(combo)
    return [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]


def png_size(p: Path) -> tuple[int, int]:
    head = p.read_bytes()[:24]
    return struct.unpack(">II", head[16:24]) if head[:8] == b"\x89PNG\r\n\x1a\n" else (0, 0)


def portal_refusal(answer: str) -> str:
    """Say what to do about a portal screenshot that didn't happen."""
    a = answer.strip()
    if a == "code 1":  # GNOME asks once per app; a dismissed or denied prompt is remembered as "no"
        return ("the desktop said no to the screenshot. Answer Allow when it asks, or reset the choice with: "
                "flatpak permission-remove screenshot screenshot (then try again)")
    if a == "timeout":
        return "nobody answered the desktop's screenshot prompt in time; try again and click Allow"
    return f"the desktop could not take the screenshot ({a or 'no answer'}); is the screen locked?"


async def _run(*cmd: str, env: dict | None = None, timeout: float = 30) -> str:
    p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                             stdin=asyncio.subprocess.DEVNULL, env=env)
    out, _ = await asyncio.wait_for(p.communicate(), timeout)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {out.decode(errors='replace')[-300:]}")
    return out.decode(errors="replace")


async def screenshot(env: Env, a: dict) -> str:
    d = tandem_home() / "screens"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{env.run_id[:8]}.png"
    if os.environ.get("WAYLAND_DISPLAY") and Path("/usr/bin/python3").exists():
        uri = await _run("/usr/bin/python3", "-I", "-c", PORTAL_SHOT, timeout=120)
        if not uri.startswith("file://"):
            raise RuntimeError(portal_refusal(uri))
        shutil.move(uri[7:], dest)  # the portal saves into ~/Pictures; keep it with Tandem instead
    elif shutil.which("import"):
        await _run("import", "-window", "root", str(dest))
    else:
        raise RuntimeError("no screenshot tool: needs a desktop portal (Wayland) or ImageMagick (X11)")
    w, h = png_size(dest)
    # shortcut: the model gets the file and size, not pixels; send the image once local vision (mmproj) is wired up.
    return f"screenshot saved to {dest} ({w}x{h} pixels). Coordinates for click and move use these pixels."


def _sock() -> Path:
    return tandem_home() / "ydotool.sock"


async def _ydotool(*args: str) -> str:
    if not shutil.which("ydotool"):
        raise RuntimeError("desktop input needs ydotool (Bazzite and Fedora ship it; elsewhere install the ydotool package)")
    sock = _sock()
    if not sock.exists():  # our own daemon on our own socket; needs write access to /dev/uinput
        await asyncio.create_subprocess_exec("ydotoold", "-p", str(sock), "-P", "0600", stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                             start_new_session=True)
        for _ in range(30):
            if sock.exists():
                break
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("could not start ydotoold: your user needs access to /dev/uinput")
    return await _run("ydotool", *args, env={**os.environ, "YDOTOOL_SOCKET": str(sock)})


async def mouse_move(env: Env, a: dict) -> str:
    await _ydotool("mousemove", "--absolute", "-x", str(a["x"]), "-y", str(a["y"]))
    return f"pointer at {a['x']},{a['y']}"


async def click(env: Env, a: dict) -> str:
    if "x" in a and "y" in a:
        await mouse_move(env, a)
    b = a.get("button", "left")
    for _ in range(2 if a.get("double") else 1):
        await _ydotool("click", BUTTONS[b])
    return f"{'double-' if a.get('double') else ''}clicked {b}" + (f" at {a['x']},{a['y']}" if "x" in a else "")


async def type_text(env: Env, a: dict) -> str:
    await _ydotool("type", "--", a["text"])
    return f"typed {len(a['text'])} characters"


async def press_key(env: Env, a: dict) -> str:
    await _ydotool("key", *key_args(a["keys"]))
    return f"pressed {a['keys']}"


async def scroll(env: Env, a: dict) -> str:
    await _ydotool("mousemove", "--wheel", "-x", "0", "-y", str(-int(a["amount"])))
    return f"scrolled {'up' if a['amount'] > 0 else 'down'} {abs(a['amount'])}"


def desktop_tools() -> list[Tool]:
    I, S = {"type": "integer", "minimum": 0}, {"type": "string"}
    def o(props, req):
        return {"type": "object", "properties": props, "required": req, "additionalProperties": False}
    return [
        Tool("desktop_screenshot", "Take a screenshot of the whole screen. Needs a human yes each time.", o({}, []),
             "external", screenshot, untrusted_output=True, timeout_s=60),
        Tool("desktop_move", "Move the mouse pointer to x,y (screenshot pixels).", o({"x": I, "y": I}, ["x", "y"]),
             "external", mouse_move),
        Tool("desktop_click", "Click a mouse button, optionally at x,y first.",
             o({"x": I, "y": I, "button": {"enum": list(BUTTONS)}, "double": {"type": "boolean"}}, []), "external", click),
        Tool("desktop_type", "Type text with the keyboard into the focused window.",
             o({"text": {"type": "string", "minLength": 1, "maxLength": 2000}}, ["text"]), "external", type_text),
        Tool("desktop_key", "Press a key or shortcut, such as enter, ctrl+s or alt+tab.", o({"keys": S}, ["keys"]),
             "external", press_key),
        Tool("desktop_scroll", "Scroll the mouse wheel: positive up, negative down.",
             o({"amount": {"type": "integer", "minimum": -20, "maximum": 20}}, ["amount"]), "external", scroll),
    ]
