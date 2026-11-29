"""Alerts by DM: Discord (bot), Telegram (bot, with replies) and phone push via ntfy.

The notifier tails the append-only audit log by id, so it never misses an event and never sends one
twice across restarts (the cursor lives in the kv table). Anything that wants to reach the user just
writes an audit event: task failures, tasks held for Claude, approvals, watchdog alerts, and a generic
`notify` event ({"title", "text"}) used by stock summaries and agents.

Replies come only from Telegram, and only from the configured chat:
  /yes <id>  /no <id>   decide an approval       /claude <id>   allow Claude for a task
  /kill                 halt every agent          /status        a one-line summary
Message text from tasks is model output: it is sent as plain text, and Discord mentions are disabled.
"""
from __future__ import annotations

import asyncio
import json
import os
import time

import httpx

from . import approvals, audit, tasks
from .db import kv_get, kv_set

CURSOR = "notify.cursor"
TG_OFFSET = "notify.telegram_offset"
WATCHED = ("task_status", "approval_requested", "watchdog_alert", "notify")
LIMITS = {"discord": 1900, "telegram": 4000, "ntfy": 3500}


def _clip(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def channels(cfg) -> list[str]:
    """Channels that are configured AND have their secret present in the environment."""
    n = cfg.notify
    out = []
    if n.discord_token_env and n.discord_user_id and os.environ.get(n.discord_token_env):
        out.append("discord")
    if n.telegram_token_env and n.telegram_chat_id and os.environ.get(n.telegram_token_env):
        out.append("telegram")
    if n.ntfy_topic_env and os.environ.get(n.ntfy_topic_env):
        out.append("ntfy")
    return out


def describe(conn, r) -> tuple[str, str, str, str] | None:
    """audit row -> (kind, dedupe key, title, text), or None if the user doesn't need to hear about it."""
    data = json.loads(r["data"])
    tid, ev = r["task_id"], r["event"]
    t = tasks.get(conn, tid) if tid else None
    if t and not t["owner_admin"]:
        return None  # alerts go to this machine's owner; another user's tasks are theirs alone
    name = f"“{_clip(t['title'], 80)}” ({tid[-8:]})" if t else ""
    if ev == "task_status" and t:
        st, why = data.get("status"), data.get("result") or ""
        if t["parent_id"] and st in ("failed", "held_for_claude"):
            return None  # the team root reports for its steps
        if st == "done" and t.get("agent_id") and not t["parent_id"]:
            a = conn.execute("SELECT name, notify FROM agents WHERE id=?", (t["agent_id"],)).fetchone()
            if a and a["notify"]:  # an agent's report is the point of running it: send it
                return "notify", f"agent:{tid}", a["name"], _clip(t["result"] or "Done.", 3500)
            return None
        if st == "failed":
            return "failed", f"failed:{tid}", "Task failed", f"{name}\n{_clip(why, 600)}"
        if st == "held_for_claude":
            if "waiting for your OK" in why:
                return ("claude", f"claude:{tid}", "Claude needed",
                        f"{name} couldn't be finished locally.\nReply /claude {tid[-8:]} to let Claude try it, "
                        f"or use the app.")
            return "held", f"held:{tid}:{why[:60]}", "Task held", f"{name}\n{_clip(why, 600)}"
        return None
    if ev == "approval_requested":
        aid = data.get("approval", "")
        args = _clip(json.dumps(data.get("args", {})), 500)
        flag = "\n(asked after reading untrusted content)" if data.get("tainted") else ""
        return ("approval", f"approval:{aid}", "Approval needed",
                f"{name} wants to run {data.get('tool')}:\n{args}{flag}\nReply /yes {aid[-8:]} or /no {aid[-8:]}")
    if ev == "watchdog_alert":
        return ("watchdog", f"watchdog:{data.get('check')}:{data.get('key', '')}", f"Tandem: {data.get('check')}",
                _clip(data.get("message", ""), 800))
    if ev == "notify":
        return ("notify", f"notify:{r['id']}", _clip(data.get("title") or "Tandem", 120),
                _clip(data.get("text", ""), 3500))
    return None


class Notifier:
    def __init__(self, daemon, http: httpx.AsyncClient | None = None, poll_s: float = 2.0):
        self.d, self.poll_s = daemon, poll_s
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(20, read=40))
        self.sent: dict[str, float] = {}
        self.discord_channel: str | None = None

    @property
    def cfg(self):
        return self.d.cfg

    @property
    def conn(self):
        return self.d.conn

    # ---------- sending ----------

    async def send(self, title: str, text: str, kind: str = "notify") -> dict[str, str]:
        """Send to every configured channel. Returns {channel: "ok" | error}."""
        res = {}
        for ch in channels(self.cfg):
            try:
                await getattr(self, f"_{ch}")(title, text, kind)
                res[ch] = "ok"
            except Exception as e:  # one broken channel must not block the others
                res[ch] = f"{type(e).__name__}: {str(e)[:200]}"
        bad = {k: v for k, v in res.items() if v != "ok"}
        if bad:
            audit.log(self.conn, "notifier", "notify_failed", {"title": title[:120], "errors": bad})
        return res

    async def _discord(self, title, text, kind):
        n = self.cfg.notify
        h = {"Authorization": f"Bot {os.environ[n.discord_token_env]}"}
        api = "https://discord.com/api/v10"
        if not self.discord_channel:
            r = await self.http.post(f"{api}/users/@me/channels", json={"recipient_id": n.discord_user_id}, headers=h)
            r.raise_for_status()
            self.discord_channel = r.json()["id"]
        r = await self.http.post(f"{api}/channels/{self.discord_channel}/messages", headers=h, json={
            "content": _clip(f"**{title}**\n{text}", LIMITS["discord"]), "allowed_mentions": {"parse": []}})
        r.raise_for_status()

    async def _telegram(self, title, text, kind):
        n = self.cfg.notify
        r = await self.http.post(f"https://api.telegram.org/bot{os.environ[n.telegram_token_env]}/sendMessage",
                                 json={"chat_id": n.telegram_chat_id, "disable_web_page_preview": True,
                                       "text": _clip(f"{title}\n{text}", LIMITS["telegram"])})
        r.raise_for_status()

    async def _ntfy(self, title, text, kind):
        n = self.cfg.notify
        prio = {"approval": "high", "claude": "high", "watchdog": "high", "failed": "default"}.get(kind, "default")
        r = await self.http.post(f"{n.ntfy_server.rstrip('/')}/{os.environ[n.ntfy_topic_env]}",
                                 content=_clip(text, LIMITS["ntfy"]).encode(),
                                 headers={"Title": title.encode("ascii", "replace").decode(), "Priority": prio,
                                          "Tags": "robot"})
        r.raise_for_status()

    # ---------- tailing the audit log ----------

    def _cursor(self) -> int:
        c = kv_get(self.conn, CURSOR)
        if c is None:  # first run: start from now, don't replay history
            last = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
            kv_set(self.conn, CURSOR, str(last))
            return last
        return int(c)

    async def tick(self) -> int:
        """Send what happened since the last tick. Returns how many messages went out."""
        cur = self._cursor()
        q = ",".join("?" * len(WATCHED))
        rows = self.conn.execute(f"SELECT * FROM audit_log WHERE id > ? AND event IN ({q}) ORDER BY id LIMIT 200",
                                 (cur, *WATCHED)).fetchall()
        last = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0] if not rows else None
        n = 0
        from .spaces import space_events
        window = self.cfg.notify.dedupe_minutes * 60
        for r in rows:
            d = describe(self.conn, r)
            sp = self.conn.execute("SELECT space_id FROM tasks WHERE id=?", (r["task_id"],)).fetchone() \
                if r["task_id"] else None
            wanted = set(space_events(self.conn, sp[0] if sp else None) or self.cfg.notify.events)
            if d and d[0] == "notify" and self.cfg.proactive.quiet_now():
                d = None  # quiet hours: reports wait in the app's chat instead of buzzing a phone
            if d and d[0] in wanted and channels(self.cfg):
                kind, key, title, text = d
                if time.time() - self.sent.get(key, 0) >= window:
                    self.sent[key] = time.time()
                    await self.send(title, text, kind)
                    n += 1
            kv_set(self.conn, CURSOR, str(r["id"]))
        if last is not None and last > cur:
            kv_set(self.conn, CURSOR, str(last))  # skip past unwatched events cheaply
        return n

    # ---------- Telegram replies ----------

    def _find(self, table: str, ref: str) -> str | None:
        try:
            return tasks.resolve_id(self.conn, table, ref)
        except SystemExit:  # resolve_id is CLI-shaped
            return None

    async def handle(self, text: str) -> str:
        """One command from the user's own Telegram chat -> the reply text."""
        parts = text.strip().split()
        if not parts:
            return ""
        cmd, arg = parts[0].split("@")[0].lower(), (parts[1] if len(parts) > 1 else "")
        actor = "human:telegram"
        if cmd in ("/yes", "/no"):
            aid = self._find("approvals", arg) if arg else None
            if not aid:
                return f"No approval {arg!r}. Pending: " + (", ".join(a["id"][-8:] for a in approvals.pending(self.conn)) or "none")
            try:
                st = approvals.decide(self.conn, aid, cmd == "/yes", actor)
            except ValueError as e:
                return str(e)
            return f"{st.capitalize()} {aid[-8:]}."
        if cmd == "/claude":
            tid = self._find("tasks", arg) if arg else None
            if not tid:
                return f"No task {arg!r}."
            try:
                requeued = tasks.allow_claude(self.conn, tid, actor)
            except ValueError as e:
                return str(e)
            self.d.poke()
            return f"Claude allowed for {tid[-8:]}." + (" It's queued again." if requeued else "")
        if cmd == "/kill":
            self.d.kill("telegram", actor=actor)
            return "Kill switch engaged. Every agent is halted. Release it in the app or with `tandem kill --release`."
        if cmd in ("/status", "/start", "/help"):
            counts = dict(self.conn.execute("SELECT status, COUNT(*) FROM tasks WHERE parent_id IS NULL"
                                            " GROUP BY status").fetchall())
            pend = len(approvals.pending(self.conn))
            held = counts.get("held_for_claude", 0)
            return (f"Running {counts.get('running', 0)}, queued {counts.get('queued', 0)}, held {held}, "
                    f"approvals waiting {pend}.\nCommands: /yes <id>, /no <id>, /claude <id>, /kill, /status")
        return "Commands: /yes <id>, /no <id>, /claude <id>, /kill, /status"

    async def telegram_once(self, long_poll_s: int = 25) -> int:
        n = self.cfg.notify
        if "telegram" not in channels(self.cfg):
            return 0
        url = f"https://api.telegram.org/bot{os.environ[n.telegram_token_env]}/getUpdates"
        stored = kv_get(self.conn, TG_OFFSET)
        if stored is None:  # first run: drop the backlog, so an old /kill or /yes can't fire now
            r = await self.http.get(url, params={"offset": -1, "timeout": 0})
            r.raise_for_status()
            res = r.json().get("result", [])
            kv_set(self.conn, TG_OFFSET, str(res[-1]["update_id"] + 1 if res else 0))
            return 0
        r = await self.http.get(url, params={"offset": int(stored), "timeout": long_poll_s,
                                             "allowed_updates": '["message"]'})
        r.raise_for_status()
        handled = 0
        for u in r.json().get("result", []):
            kv_set(self.conn, TG_OFFSET, str(u["update_id"] + 1))
            m = u.get("message") or {}
            if str((m.get("chat") or {}).get("id")) != str(n.telegram_chat_id) or not m.get("text"):
                if m:
                    audit.log(self.conn, "notifier", "telegram_ignored", {"chat": (m.get("chat") or {}).get("id")})
                continue
            reply = await self.handle(m["text"])
            if reply:
                await self._telegram("Tandem", reply, "notify")
            handled += 1
        return handled

    async def run(self) -> None:
        async def tail():
            while True:
                try:
                    await self.tick()
                except Exception as e:
                    audit.log(self.conn, "notifier", "notify_error", {"error": repr(e)[:300]})
                    await asyncio.sleep(30)
                await asyncio.sleep(self.poll_s)

        async def replies():
            while True:
                try:
                    if not await self.telegram_once():
                        await asyncio.sleep(1 if "telegram" in channels(self.cfg) else 30)
                except (httpx.HTTPError, ValueError, KeyError):
                    await asyncio.sleep(30)  # offline or bad token: retry quietly

        await asyncio.gather(tail(), replies())
