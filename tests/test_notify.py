import asyncio
import json
from types import SimpleNamespace

import httpx

from evals.harness import make_cfg
from tandem import approvals, audit, db, killswitch, tasks
from tandem.agent.loop import start_run
from tandem.notify import Notifier, channels
from tandem.router import Route


class Fake:
    """Records every request; answers like Discord / Telegram / ntfy would."""

    def __init__(self, updates=None):
        self.reqs, self.updates = [], list(updates or [])

    def __call__(self, req: httpx.Request):
        self.reqs.append(req)
        u = str(req.url)
        if u.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": "dm1"})
        if "getUpdates" in u:
            off = int(req.url.params.get("offset"))
            if off == -1:
                return httpx.Response(200, json={"ok": True, "result": self.updates[-1:]})
            return httpx.Response(200, json={"ok": True, "result": [x for x in self.updates if x["update_id"] >= off]})
        return httpx.Response(200, json={"ok": True})

    def bodies(self, part):
        return [r.content.decode() for r in self.reqs if part in str(r.url)]


def make(tmp_path, monkeypatch, updates=None, **notify):
    monkeypatch.setenv("DISCORD_T", "dtok")
    monkeypatch.setenv("TG_T", "ttok")
    monkeypatch.setenv("NTFY_T", "secret-topic")
    conn = db.connect(tmp_path / "n.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})
    for k, v in {"discord_token_env": "DISCORD_T", "discord_user_id": "42", "telegram_token_env": "TG_T",
                 "telegram_chat_id": "7", "ntfy_topic_env": "NTFY_T", **notify}.items():
        setattr(cfg.notify, k, v)
    fake = Fake(updates)
    d = SimpleNamespace(cfg=cfg, conn=conn, poked=0, killed=None)
    d.poke = lambda: setattr(d, "poked", d.poked + 1)
    d.kill = lambda reason, actor: setattr(d, "killed", actor)
    return Notifier(d, http=httpx.AsyncClient(transport=httpx.MockTransport(fake))), fake, conn


def test_channels_need_config_and_secret(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path, {})
    assert channels(cfg) == []
    cfg.notify.telegram_token_env, cfg.notify.telegram_chat_id = "TG_T", "7"
    assert channels(cfg) == []  # env var missing
    monkeypatch.setenv("TG_T", "x")
    assert channels(cfg) == ["telegram"]


def test_tail_sends_failures_holds_and_approvals_once(tmp_path, monkeypatch):
    nt, fake, conn = make(tmp_path, monkeypatch)
    old = tasks.create(conn, "before the notifier started")
    tasks.set_status(conn, old, "failed", "old news")
    assert asyncio.run(nt.tick()) == 0  # first tick starts from now: no history replay

    t1 = tasks.create(conn, "build the thing")
    tasks.set_status(conn, t1, "failed", "tests failed")
    t2 = tasks.create(conn, "hard thing")
    tasks.set_status(conn, t2, "held_for_claude", f"needs Claude but waiting for your OK (tandem allow-claude {t2[-8:]})")
    rid = start_run(SimpleNamespace(conn=conn), tasks.get(conn, t1), Route("run", 1, "local", "m", "r"))
    aid = approvals.request(conn, rid, t1, "email_send", {"to": "a@b.c"}, "external")
    audit.log(conn, "stocks", "notify", {"title": "Stocks today", "text": "NVDA pullback to 10 EMA"})
    audit.log(conn, "daemon", "kill_engaged", {})  # not something we DM about
    assert asyncio.run(nt.tick()) == 4

    tg = [json.loads(b)["text"] for b in fake.bodies("sendMessage")]
    assert any("Task failed" in m and "build the thing" in m for m in tg)
    assert any(f"/claude {t2[-8:]}" in m for m in tg)
    assert any(f"/yes {aid[-8:]}" in m for m in tg)
    assert any("NVDA" in m for m in tg)
    assert not any("old news" in m for m in tg)
    discord = [json.loads(b) for b in fake.bodies("/messages")]
    assert len(discord) == 4 and all(m["allowed_mentions"] == {"parse": []} for m in discord)
    assert len(fake.bodies("/users/@me/channels")) == 1  # DM channel opened once
    ntfy = [r for r in fake.reqs if "secret-topic" in str(r.url)]
    assert len(ntfy) == 4 and any(r.headers["priority"] == "high" for r in ntfy)

    n_before = len(fake.reqs)
    tasks.set_status(conn, t1, "failed", "tests failed")  # same failure again inside the window
    assert asyncio.run(nt.tick()) == 0 and len(fake.reqs) == n_before
    # a fresh notifier resumes from the stored cursor, not from the start
    nt2 = Notifier(nt.d, http=nt.http)
    assert asyncio.run(nt2.tick()) == 0


def test_event_filter_and_team_steps(tmp_path, monkeypatch):
    nt, fake, conn = make(tmp_path, monkeypatch, events=["approval"])
    asyncio.run(nt.tick())
    t = tasks.create(conn, "x")
    tasks.set_status(conn, t, "failed", "nope")
    assert asyncio.run(nt.tick()) == 0
    nt.cfg.notify.events = ["failed"]
    root = tasks.create(conn, "root")
    kid = tasks.create(conn, "step", parent_id=root, actor="planner")
    tasks.set_status(conn, kid, "failed", "step broke")
    assert asyncio.run(nt.tick()) == 0  # the root reports, not each step


def test_one_broken_channel_does_not_block_others(tmp_path, monkeypatch):
    nt, fake, conn = make(tmp_path, monkeypatch)

    def flaky(req):
        if "discord" in str(req.url):
            return httpx.Response(401, json={"message": "401: Unauthorized"})
        return fake(req)
    nt.http = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
    res = asyncio.run(nt.send("t", "x"))
    assert res["telegram"] == "ok" and res["ntfy"] == "ok" and "401" in res["discord"]
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='notify_failed'").fetchone()[0] == 1


def _msg(uid, chat, text):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


def test_telegram_replies_only_from_the_owner(tmp_path, monkeypatch):
    nt, fake, conn = make(tmp_path, monkeypatch)
    t = tasks.create(conn, "needs claude")
    tasks.set_status(conn, t, "held_for_claude", "waiting for your OK")
    rid = start_run(SimpleNamespace(conn=conn), tasks.get(conn, t), Route("run", 1, "local", "m", "r"))
    aid = approvals.request(conn, rid, t, "http_post", {"url": "https://x"}, "external")

    fake.updates = [_msg(1, 7, "/kill")]  # sent before Tandem started: must be ignored
    assert asyncio.run(nt.telegram_once(0)) == 0 and nt.d.killed is None
    fake.updates = [_msg(2, 999, f"/yes {aid[-8:]}"),  # a stranger
                    _msg(3, 7, f"/yes {aid[-8:]}"), _msg(4, 7, f"/claude {t[-8:]}"), _msg(5, 7, "/status")]
    assert asyncio.run(nt.telegram_once(0)) == 3
    a = conn.execute("SELECT status, decided_by FROM approvals WHERE id=?", (aid,)).fetchone()
    assert (a["status"], a["decided_by"]) == ("approved", "human:telegram")
    assert "claude_ok" in tasks.get(conn, t)["tags"] and tasks.get(conn, t)["status"] == "queued" and nt.d.poked == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='telegram_ignored'").fetchone()[0] == 1
    replies = [json.loads(b)["text"] for b in fake.bodies("sendMessage")]
    assert any("Approved" in r for r in replies) and any("Claude allowed" in r for r in replies)
    assert any("approvals waiting 0" in r for r in replies)
    assert asyncio.run(nt.telegram_once(0)) == 0  # offset advanced: nothing handled twice

    fake.updates = [_msg(6, 7, "/kill"), _msg(7, 7, "/yes nope"), _msg(8, 7, "/claude nope")]
    assert asyncio.run(nt.telegram_once(0)) == 3
    assert nt.d.killed == "human:telegram"
    replies = [json.loads(b)["text"] for b in fake.bodies("sendMessage")]
    assert any("No approval 'nope'" in r for r in replies) and any("No task 'nope'" in r for r in replies)


def test_notify_test_endpoint_and_cli(tmp_path, monkeypatch, capsys):
    from tandem import cli, config
    cfg = make_cfg(tmp_path, {})
    config.save(cfg)
    assert cli.main(["notify", "status"]) == 0
    assert "nowhere yet" in capsys.readouterr().out
    assert cli.main(["notify", "test"]) == 1
    from fastapi.testclient import TestClient
    from tandem.web.app import create_app, token
    c = TestClient(create_app(db.connect(embed_dim=4)))
    c.headers["X-Tandem-Token"] = token()
    assert c.post("/api/notify/test").status_code == 400
    assert c.get("/api/settings").json()["notify"]["channels"] == []
    killswitch.release()
