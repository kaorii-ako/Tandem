"""Built-in tools. Each declares its risk tier; permissions.decide() turns tier + folder into a verdict."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import os
import re
import smtplib
import socket
import subprocess
from email.message import EmailMessage
from urllib.parse import urlparse

import httpx

from ..config import home
from ..db import new_id
from ..permissions import shell_tier
from ..sandbox import podman_argv, run_cmd
from .registry import Env, Registry, Tool


def obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S = {"type": "string"}


# ---------- filesystem (always inside the sandbox) ----------

async def fs_list(env: Env, a: dict) -> str:
    p = env.sandbox.resolve(a.get("path", "."))
    entries = []
    for child in sorted(p.iterdir()):
        if child.name == ".git":
            continue
        entries.append(child.name + ("/" if child.is_dir() else f"  ({child.stat().st_size} bytes)"))
    return "\n".join(entries[:500]) or "(empty)"


async def fs_read(env: Env, a: dict) -> str:
    p = env.sandbox.resolve(a["path"])
    data = p.read_bytes()
    if b"\0" in data[:4096]:
        return f"(binary file, {len(data)} bytes)"
    return data.decode(errors="replace")


async def fs_write(env: Env, a: dict) -> str:
    p = env.sandbox.resolve(a["path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a["content"], encoding="utf-8", newline="")  # exactly what the agent wrote: no CRLF on Windows
    return f"wrote {len(a['content'])} chars to {a['path']}"


async def fs_delete(env: Env, a: dict) -> str:
    p = env.sandbox.resolve(a["path"])
    if p == env.sandbox.root.resolve():
        raise PermissionError("refusing to delete the sandbox root")
    if p.is_dir():
        import shutil
        shutil.rmtree(p)
    else:
        p.unlink()
    return f"deleted {a['path']} (in the sandbox; the diff shows it)"


async def grep(env: Env, a: dict) -> str:
    rx = re.compile(a["pattern"])
    root = env.sandbox.resolve(a.get("path", "."))
    hits = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for f in files:
            fp = os.path.join(dirpath, f)
            try:
                with open(fp, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        if rx.search(line):
                            hits.append(f"{os.path.relpath(fp, env.sandbox.root)}:{i}: {line.rstrip()[:200]}")
                            if len(hits) >= 200:
                                return "\n".join(hits) + "\n(first 200 matches)"
            except (OSError, UnicodeError):
                continue
    return "\n".join(hits) or "no matches"


# ---------- shell ----------

async def shell(env: Env, a: dict) -> str:
    cfg = env.cfg
    name = None
    if shell_tier(cfg) == "sandbox_write":
        name = f"tandem-{new_id()}"
        argv = podman_argv(env.sandbox, cfg.sandbox.image, a["command"], name)
    else:  # approved by a human (tier external): run on the host, in the sandbox folder
        from ..sandbox import shell_argv
        argv = shell_argv(a["command"])
    try:
        code, out = await run_cmd(argv, env.sandbox.root, timeout=240, max_chars=cfg.limits.tool_output_chars)
    finally:
        if name:  # killing the podman client leaves the container running; remove it explicitly
            await asyncio.to_thread(subprocess.run, ["podman", "rm", "-f", "-t", "0", name], capture_output=True)
    return f"exit code {code}\n{out}"


# ---------- network ----------

def _check_url(url: str, cfg) -> None:
    """Block SSRF: only public http(s) hosts; never localhost (Tandem's own API, the model server)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs are allowed")
    if cfg.web.allow_domains and not any(u.hostname == d or u.hostname.endswith("." + d) for d in cfg.web.allow_domains):
        raise PermissionError(f"{u.hostname} is not in web.allow_domains")
    for info in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80)):
        ip = ipaddress.ip_address(info[4][0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        # shortcut: httpx resolves the name again, so DNS rebinding can still swap the address; pin the IP if it matters
        if not ip.is_global or ip.is_multicast:  # also CGNAT/Tailscale (100.64/10), which is_private misses
            raise PermissionError(f"{u.hostname} resolves to a private address; refusing")


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1>", " ", s)
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", s)).strip()


async def web_fetch(env: Env, a: dict) -> str:
    url = a["url"]
    async with httpx.AsyncClient(timeout=20, follow_redirects=False,
                                 headers={"User-Agent": "Tandem/0.1 (local agent)"}) as c:
        for _ in range(4):
            await asyncio.to_thread(_check_url, url, env.cfg)
            r = await c.get(url)
            if r.is_redirect and "location" in r.headers:
                url = str(r.url.join(r.headers["location"]))
                continue
            break
        body = r.content[: env.cfg.web.max_bytes].decode(r.encoding or "utf-8", errors="replace")
    text = html_to_text(body) if "html" in r.headers.get("content-type", "") else body
    return f"HTTP {r.status_code} {url}\n\n{text}"


async def http_post(env: Env, a: dict) -> str:
    await asyncio.to_thread(_check_url, a["url"], env.cfg)
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as c:
        r = await c.post(a["url"], content=a["body"], headers={"Content-Type": a.get("content_type", "application/json")})
    return f"HTTP {r.status_code}\n{r.text[:2000]}"


async def email_send(env: Env, a: dict) -> str:
    e = env.cfg.email
    msg = EmailMessage()
    msg["To"], msg["Subject"] = a["to"], a["subject"]
    msg["From"] = e.from_addr or "tandem@localhost"
    msg.set_content(a["body"])
    if not e.smtp_host:
        out = home() / "outbox"
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{new_id()}.eml"
        path.write_bytes(bytes(msg))
        return f"no SMTP configured; saved to {path}"

    def send():
        with smtplib.SMTP(e.smtp_host, e.smtp_port, timeout=30) as s:
            s.starttls()
            if e.username_env:
                s.login(os.environ.get(e.username_env, ""), os.environ.get(e.password_env, ""))
            s.send_message(msg)
    await asyncio.to_thread(send)
    return f"sent to {a['to']}"


# ---------- memory ----------

async def memory_search(env: Env, a: dict) -> str:
    from .. import tasks
    from ..memory.store import render
    mem = env.extra.get("memory")
    if not mem:
        return "memory is not enabled"
    from ..auth import owner_of
    items = await mem.search(a["query"], k=5,
                             include_private=env.extra.get("provider") not in ("claude", "claude_code"),
                             space_id=env.task.get("space_id"), owner=owner_of(env.task))
    if any(m["private"] for m in items) and not env.task.get("pin_local"):
        tasks.pin(env.conn, env.task["id"], "read a private memory")  # sticky: never escalates now
        env.task["pin_local"] = 1
    if any(m["untrusted"] for m in items):
        env.taint()
    return render(items)


async def memory_note(env: Env, a: dict) -> str:
    mem = env.extra.get("memory")
    if not mem:
        return "memory is not enabled"
    mid = await mem.add("semantic", a["content"], "run", env.run_id, untrusted=env.tainted,
                        private=bool(env.task.get("pin_local")), actor=f"agent:{env.run_id}",
                        space_id=env.task.get("space_id"), owner_id=env.task.get("owner_id"))
    return f"noted ({'untrusted' if env.tainted else 'trusted'} memory {mid[-8:]})"


async def stocks_snapshot(env: Env, a: dict) -> str:
    from ..stocks.desk import snapshot
    s = snapshot(env.conn, env.cfg)
    r, st = s["regime"], s["stats"]
    lines = [f"Market ({env.cfg.stocks.benchmark}): {r['label']}, {r['why']}.",
             f"Paper account: equity {st['equity']:.2f} ({st['return_pct']:+.2f}%), cash {st['cash']:.2f}, "
             f"{st['closed']} closed trades" + (f", win rate {st['win_rate']}%, avg {st['avg_r']}R" if st["closed"] else ""),
             f"Last processed bar: {s['last_day'] or 'none yet'}"]
    for row in s["rows"]:
        if not row.get("ok"):
            lines.append(f"{row['symbol']}: {row.get('why')}")
            continue
        setups = "; ".join(("TRADE " if x["trade"] else "") + x["label"] +
                           (f" (entry {x['entry']:.2f}, stop {x['stop']:.2f})" if x.get("trade") else "") for x in row["setups"])
        lines.append(f"{row['symbol']}: close {row['close']:.2f}, RS rank {row.get('rs_rank')}, ADR {row['adr'] or 0:.1f}%, "
                     f"{row['ext50'] or 0:+.0f}% vs 50 SMA, trend {'up' if row.get('trend') else 'no'}; {setups or 'no setup'}")
    for p in s["positions"]:
        lines.append(f"{'Short' if p['side'] == 'short' else 'Holding'} {p['qty']} {p['symbol']} from {p['entry']:.2f}, stop {p['stop']:.2f}, last {p['last']:.2f} "
                     f"({p['r_now']:+.1f}R){', third taken' if p['partial_taken'] else ''}")
    return "\n".join(lines)


def default_registry(cfg) -> Registry:
    from ..connectors import connector_tools
    reg = _builtin_registry(cfg)
    reg.add(Tool("stocks_snapshot", "Today's stock screen, market condition and paper positions (paper trading only).",
                 obj({}, []), "read", stocks_snapshot, untrusted_output=True))
    for t in connector_tools(cfg):
        reg.add(t)
    if cfg.desktop.enabled:
        from .desktop import desktop_tools
        for t in desktop_tools():
            reg.add(t)
    return reg


def _builtin_registry(cfg) -> Registry:
    return Registry([
        Tool("fs_list", "List a folder in the workspace.", obj({"path": S}, []), "read", fs_list),
        Tool("fs_read", "Read a text file from the workspace.", obj({"path": S}, ["path"]), "read", fs_read,
             untrusted_output=True),
        Tool("grep", "Search files in the workspace with a regular expression.",
             obj({"pattern": S, "path": S}, ["pattern"]), "read", grep, untrusted_output=True),
        Tool("fs_write", "Create or overwrite a file in the workspace.", obj({"path": S, "content": S}, ["path", "content"]),
             "sandbox_write", fs_write),
        Tool("fs_delete", "Delete a file or folder in the workspace.", obj({"path": S}, ["path"]), "sandbox_write", fs_delete),
        Tool("shell", "Run a shell command in the workspace (no network).", obj({"command": S}, ["command"]),
             shell_tier(cfg), shell, untrusted_output=True),
        Tool("web_fetch", "Fetch a public web page (GET) and return its text.", obj({"url": S}, ["url"]), "read",
             web_fetch, untrusted_output=True, timeout_s=60),
        Tool("http_post", "Send an HTTP POST to an external service.",
             obj({"url": S, "body": S, "content_type": S}, ["url", "body"]), "external", http_post),
        Tool("memory_search", "Search Tandem's long-term memory.", obj({"query": S}, ["query"]), "read", memory_search),
        Tool("memory_note", "Save a fact worth remembering for future tasks.", obj({"content": S}, ["content"]),
             "read", memory_note),
        Tool("email_send", "Send an email.", obj({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]),
             "external", email_send),
    ])
