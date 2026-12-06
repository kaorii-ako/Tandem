"""The chat-first app's backend: chats (threads), task cancel, Today, quick capture, "done when", playbooks,
the About you profile, stock cards, live events and quiet hours."""
import asyncio
import json
import sqlite3
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest
from conftest import exists_cmd
from fastapi.testclient import TestClient

from evals.harness import make_cfg, make_ctx
from tandem import approvals, auth, capture, config, connectors, criteria, db, playbooks, spaces, tasks, today
from tandem.agent.loop import run_task, start_run
from tandem.config import AutonomyRule
from tandem.router import Route
from tandem.web.app import create_app, token


@pytest.fixture(autouse=True)
def no_market_fetch(monkeypatch):
    """Tests feed their own bars; /analyze must never replace them with live prices (CI has network access)."""
    from tandem.stocks import desk

    async def offline(conn, http, symbols):
        return {}
    monkeypatch.setattr(desk, "refresh", offline)

PW = "correct horse battery"


@pytest.fixture
def client(conn, tmp_path):
    cfg = make_cfg(tmp_path, {})
    config.save(cfg)
    today.clear()
    c = TestClient(create_app(conn))
    c.headers["X-Tandem-Token"] = token()
    return c


@pytest.fixture
def public(tmp_path):
    cfg = make_cfg(tmp_path, {})
    cfg.public.enabled, cfg.public.hosts, cfg.public.secure_cookies = True, ["tandem.example.com"], False
    config.save(cfg)
    conn = db.connect(embed_dim=4)
    for name, admin in (("admin", True), ("alice", False), ("bob", False)):
        auth.create_user(conn, name, PW, admin=admin)
    today.clear()
    return conn


def signed_in(conn, who):
    c = TestClient(create_app(conn))
    r = c.post("/api/auth/login", json={"username": who, "password": PW})
    assert r.status_code == 200, r.text
    c.headers["X-Tandem-Token"] = r.json()["csrf"]
    return c


# ---------- migration ----------

def test_migration_puts_old_messages_in_one_earlier_thread(tmp_path):
    p = tmp_path / "old.db"
    conn = db.connect(p, embed_dim=4)
    conn.execute("DROP TABLE threads")
    conn.execute("DROP TABLE playbooks")
    conn.execute("DROP TABLE claude_code_runs")  # added in migration 10; a version-8 database predates it
    raw = sqlite3.connect(p)  # rebuild a version-8 chat table: no thread column
    raw.close()
    conn.execute("CREATE TABLE chat8 AS SELECT id, role, text, task_id, owner_id, created_at FROM chat")
    conn.execute("DROP TABLE chat")
    conn.execute("ALTER TABLE chat8 RENAME TO chat")
    conn.execute("INSERT INTO chat (role, text, owner_id, created_at) VALUES ('user','hi',NULL,'2026-01-01')")
    conn.execute("INSERT INTO chat (role, text, owner_id, created_at) VALUES ('user','yo','u1','2026-01-02')")
    for col in ("kind", "tint"):
        pass
    conn.execute("CREATE TABLE spaces9 AS SELECT id, name, description, scope_dir, alert_events, accounts, archived,"
                 " owner_id, created_at FROM spaces")
    conn.execute("DROP TABLE spaces")
    conn.execute("ALTER TABLE spaces9 RENAME TO spaces")
    conn.execute("INSERT INTO spaces (id, name, description, alert_events, accounts, archived, created_at) VALUES"
                 " ('s1','Life','','[]','[]',0,'t')")
    conn.execute("CREATE TABLE tasks9 AS SELECT * FROM tasks")
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DROP TABLE tasks")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(tasks9)") if r[1] != "criteria"]
    conn.execute(f"CREATE TABLE tasks AS SELECT {', '.join(cols)} FROM tasks9")
    conn.execute("DROP TABLE tasks9")
    conn.execute("DROP INDEX IF EXISTS chat_thread")
    conn.execute("DROP INDEX IF EXISTS threads_owner")
    conn.execute("DROP INDEX IF EXISTS playbooks_owner")
    conn.execute("PRAGMA user_version=8")
    conn.close()
    conn = db.connect(p, embed_dim=4)
    ths = [dict(r) for r in conn.execute("SELECT * FROM threads ORDER BY owner_id")]
    assert [t["title"] for t in ths] == ["Earlier", "Earlier"] and {t["owner_id"] for t in ths} == {None, "u1"}
    assert conn.execute("SELECT COUNT(*) FROM chat WHERE thread_id IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM spaces WHERE id='s1'").fetchone()[0] == "life"


# ---------- chats ----------

def test_threads_keep_their_own_context(client, conn):
    a = client.post("/api/chat", json={"text": "Plan the robotics trip", "new_thread": True}).json()
    b = client.post("/api/chat", json={"text": "Fix the flaky test", "new_thread": True}).json()
    assert a["thread_id"] != b["thread_id"]
    a2 = client.post("/api/chat", json={"text": "Add the bus times", "thread_id": a["thread_id"]}).json()
    spec = tasks.get(conn, a2["task_id"])["spec"]
    assert "Plan the robotics trip" in spec and "flaky test" not in spec  # context from this chat only
    ths = client.get("/api/threads").json()["threads"]
    assert [t["title"] for t in ths] == ["Plan the robotics trip", "Fix the flaky test"]  # most recent first
    msgs = client.get(f"/api/chat?thread={a['thread_id']}").json()["messages"]
    assert [m["text"] for m in msgs] == ["Plan the robotics trip", "Add the bus times"]
    assert client.post(f"/api/threads/{b['thread_id']}", json={"title": "Flaky test"}).json()["title"] == "Flaky test"
    client.post(f"/api/threads/{b['thread_id']}", json={"archived": True})
    assert [t["id"] for t in client.get("/api/threads").json()["threads"]] == [a["thread_id"]]
    assert client.get("/api/threads?q=flaky&archived=true").json()["threads"][0]["id"] == b["thread_id"]
    # no thread given: the most recent chat, as before
    c = client.post("/api/chat", json={"text": "and lunch"}).json()
    assert c["thread_id"] == a["thread_id"]
    new = client.post("/api/threads", json={}).json()
    d = client.post("/api/chat", json={"text": "Weekend ideas", "thread_id": new["id"]}).json()
    assert d["thread_id"] == new["id"]
    assert client.get("/api/threads").json()["threads"][0]["title"] == "Weekend ideas"
    assert client.post("/api/chat", json={"text": "x", "thread_id": "nope"}).status_code == 404


def test_one_user_never_sees_another_users_threads(public):
    a, b = signed_in(public, "alice"), signed_in(public, "bob")
    ta = a.post("/api/chat", json={"text": "alice's diary", "new_thread": True}).json()["thread_id"]
    tb = b.post("/api/chat", json={"text": "bob's errand", "new_thread": True}).json()["thread_id"]
    assert [t["id"] for t in b.get("/api/threads").json()["threads"]] == [tb]
    assert b.get("/api/threads?q=diary").json()["threads"] == []
    assert b.get(f"/api/chat?thread={ta}").status_code == 404
    assert b.post("/api/chat", json={"text": "sneak in", "thread_id": ta}).status_code == 404
    assert b.post(f"/api/threads/{ta}", json={"title": "mine now"}).status_code == 404
    assert b.post(f"/api/threads/{ta}", json={"archived": True}).status_code == 404
    assert [m["text"] for m in a.get(f"/api/chat?thread={ta}").json()["messages"]] == ["alice's diary"]
    # without a thread id, bob's send goes to bob's own latest chat, never alice's
    r = b.post("/api/chat", json={"text": "more"}).json()
    assert r["thread_id"] == tb
    admin = signed_in(public, "admin")
    assert admin.get(f"/api/chat?thread={ta}").status_code == 404  # admins don't read other people's chats
    assert admin.get("/api/threads").json()["threads"] == []


# ---------- cancel one task ----------

def test_cancel_a_queued_task_and_its_steps(client, conn):
    tid = client.post("/api/chat", json={"text": "long job"}).json()["task_id"]
    kid = tasks.create(conn, "step", parent_id=tid)
    r = client.post(f"/api/tasks/{tid}/cancel").json()
    assert r == {"cancelled": True, "status": "cancelled"}
    assert tasks.get(conn, tid)["status"] == "cancelled" and tasks.get(conn, kid)["status"] == "cancelled"
    assert tasks.get(conn, tid)["result"] == "stopped by you"
    assert client.post(f"/api/tasks/{tid}/cancel").json()["cancelled"] is False


def test_cancel_a_running_task_through_the_daemon(tmp_path, conn):
    from tandem.daemon import Daemon
    from tandem.models import fake
    cfg = make_cfg(tmp_path, {})
    config.save(cfg)

    class Slow(fake.FakeClient):
        async def complete(self, *a, **k):
            await asyncio.sleep(30)

    async def go():
        d = Daemon(cfg, conn, clients={"local": Slow([]), "claude": Slow([])}, poll_s=0.05)
        app = create_app(conn, daemon=d)
        stop = asyncio.Event()
        run = asyncio.create_task(d.run(stop))
        tid = tasks.create(conn, "slow")
        d.poke()
        for _ in range(100):
            await asyncio.sleep(0.02)
            if tid in d.running and tasks.get(conn, tid)["status"] == "running":
                break
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                                     headers={"X-Tandem-Token": token()}) as c:
            r = (await c.post(f"/api/tasks/{tid}/cancel")).json()
        await asyncio.sleep(0.1)
        stop.set()
        await run
        return tid, r
    tid, r = asyncio.run(go())
    assert r["cancelled"] and tasks.get(conn, tid)["status"] == "cancelled"
    assert tasks.get(conn, tid)["result"] == "stopped by you"
    assert conn.execute("SELECT status FROM runs WHERE task_id=?", (tid,)).fetchone()[0] == "killed"


# ---------- Today ----------

def _connect(monkeypatch, outputs: dict):
    monkeypatch.setattr(connectors, "connected", lambda cfg, acc: acc in {k.split(":")[0] for k in outputs})
    for key, text in outputs.items():
        fn = key.split(":")[1]

        async def f(env, a, _t=text):
            return _t
        monkeypatch.setattr(connectors, fn, f)


def test_today_life_from_real_sources_only(client, conn, monkeypatch):
    sid = client.post("/api/spaces", json={"name": "Life", "accounts": ["google", "linear"]}).json()["id"]
    assert spaces.get_space(conn, sid)["kind"] == "life"
    d = client.get(f"/api/today?space={sid}").json()
    assert d["kind"] == "life"
    for k in ("calendar", "coursework", "email", "issues"):
        assert d["sections"][k] == {"items": [], "source": d["sections"][k]["source"], "connected": False}
    today.clear()
    _connect(monkeypatch, {"google:calendar_events": "2026-11-29 09:00 Chemistry lab @ Room 4",
                           "google:classroom_coursework": "2026-11-30 Math: Worksheet 7 https://x\n"
                                                          "2026-12-01 Art: Sketch (turned in) https://y",
                           "google:gmail_search": "no matching email",
                           "linear:linear_issues": "KAO-1 [Todo] Essay due 2026-12-01 https://l\nKAO-2 [Todo] No date"})
    d = client.get(f"/api/today?space={sid}").json()["sections"]
    assert [i["text"] for i in d["calendar"]["items"]] == ["2026-11-29 09:00 Chemistry lab @ Room 4"]
    assert [i["text"] for i in d["coursework"]["items"]] == ["2026-11-30 Math: Worksheet 7 https://x"]
    assert d["email"] == {"items": [], "source": "Gmail", "connected": True}  # connected, nothing waiting
    assert [i["text"] for i in d["issues"]["items"]] == ["KAO-1 [Todo] Essay due 2026-12-01 https://l"]


def test_today_dev_stocks_general_and_needs(client, conn, monkeypatch, tmp_path):
    dev = client.post("/api/spaces", json={"name": "Dev", "accounts": ["github"]}).json()["id"]
    _connect(monkeypatch, {"github:github_ci_runs": "o/r run 1 'CI' on main: completed/failure (x) https://ci\n"
                                                    "    failed job 2 'test' at step: pytest\n"
                                                    "o/r run 3 'CI' on dev: completed/success (x) https://ok",
                           "github:github_list_prs": "o/r#4 Add flag by me; reviewers requested: you; updated x https://pr"})
    d = client.get(f"/api/today?space={dev}").json()["sections"]
    assert [i["text"] for i in d["ci"]["items"]] == ["o/r run 1 'CI' on main: completed/failure (x) https://ci"]
    assert d["prs"]["items"][0]["text"].startswith("o/r#4") and d["changes"]["items"] == []
    held = tasks.create(conn, "hard one", space_id=dev)
    tasks.set_status(conn, held, "held_for_claude", "waiting for your OK")
    today.clear()
    needs = client.get(f"/api/today?space={dev}").json()["sections"]["needs"]["items"]
    assert needs == [{"text": "“hard one” is waiting for your OK to use Claude", "task": held}]
    gen = client.post("/api/spaces", json={"name": "Random"}).json()["id"]
    g = client.get(f"/api/today?space={gen}").json()
    assert g["kind"] == "general" and set(g["sections"]) == {"needs"}
    st = client.post("/api/spaces", json={"name": "Stocks"}).json()["id"]
    s = client.get(f"/api/today?space={st}").json()["sections"]
    assert s["regime"]["connected"] is False  # nothing watched yet: no line at all


def test_today_is_never_stale_after_a_write(client, conn):
    """A write anywhere (the API, an agent finishing, another process) is reflected by the next Today read."""
    sid = client.post("/api/spaces", json={"name": "Life"}).json()["id"]
    tid = tasks.create(conn, "email the teacher", space_id=sid)
    rid = start_run(SimpleNamespace(conn=conn), tasks.get(conn, tid), Route("run", 1, "local", "m", "r"))
    aid = approvals.request(conn, rid, tid, "gmail_send", {"to": "t@school"}, "external")
    items = client.get(f"/api/today?space={sid}").json()["sections"]["needs"]["items"]
    assert any(i.get("approval") == aid for i in items)
    assert client.post(f"/api/approvals/{aid}", json={"approve": False}).status_code == 200
    items = client.get(f"/api/today?space={sid}").json()["sections"]["needs"]["items"]
    assert not [i for i in items if i.get("approval") == aid]  # decided: gone, not shown for 60 more seconds

    held = tasks.create(conn, "hard one", space_id=sid)
    items = client.get(f"/api/today?space={sid}").json()["sections"]["needs"]["items"]
    assert not any(i.get("task") == held for i in items)
    tasks.set_status(conn, held, "held_for_claude", "waiting for your OK")  # a write outside the API, like the daemon's
    items = client.get(f"/api/today?space={sid}").json()["sections"]["needs"]["items"]
    assert any(i.get("task") == held for i in items)
    tasks.set_status(conn, held, "done", "ok")
    items = client.get(f"/api/today?space={sid}").json()["sections"]["needs"]["items"]
    assert not any(i.get("task") == held for i in items)


def test_today_hides_connectors_from_non_admins(public, monkeypatch):
    _connect(monkeypatch, {"google:calendar_events": "2026-11-29 09:00 Secret meeting"})
    a = signed_in(public, "alice")
    sid = a.post("/api/spaces", json={"name": "Life"}).json()["id"]
    public.execute("UPDATE spaces SET accounts='[\"google\"]' WHERE id=?", (sid,))
    d = a.get(f"/api/today?space={sid}").json()["sections"]
    assert d["calendar"] == {"items": [], "source": "Google Calendar", "connected": False}


# ---------- quick capture ----------

def _daemon_ctx(conn, cfg):
    ctx, _ = make_ctx(conn, cfg)
    return ctx


def test_quick_capture_without_linear_keeps_a_local_reminder(client, conn, tmp_path):
    sid = client.post("/api/spaces", json={"name": "Life"}).json()["id"]
    r = client.post("/api/chat", json={"text": "remind me to buy chalk", "space": sid}).json()
    assert r["capture"]
    t = tasks.get(conn, r["task_id"])
    assert "capture" in t["tags"] and t["title"] == "Capture: buy chalk"
    cfg = make_cfg(tmp_path, {})
    assert asyncio.run(capture.run(_daemon_ctx(conn, cfg), r["task_id"])) == "done"
    m = conn.execute("SELECT * FROM memories WHERE content='Reminder: buy chalk'").fetchone()
    assert m["space_id"] == sid and m["private"] == 1 and m["untrusted"] == 0
    # outside a Life space, "remind me" is an ordinary request
    r2 = client.post("/api/chat", json={"text": "remind me what an EMA is"}).json()
    assert "capture" not in r2


def test_quick_capture_with_linear_asks_first(client, conn, tmp_path, monkeypatch):
    sid = client.post("/api/spaces", json={"name": "Life", "accounts": ["linear"]}).json()["id"]
    made = []

    async def create_issue(env, a):
        made.append(a["title"])
        return "created KAO-9 https://linear.app/x"
    monkeypatch.setattr(connectors, "connected", lambda cfg, acc: acc == "linear")
    cfg = make_cfg(tmp_path, {})
    ctx = _daemon_ctx(conn, cfg)
    ctx.tools.tools["linear_create_issue"].fn = create_issue
    r = client.post("/api/chat", json={"text": "todo: email Mr. Lee about the lab", "space": sid}).json()

    async def go():
        job = asyncio.create_task(capture.run(ctx, r["task_id"]))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if approvals.pending(conn):
                break
        p = approvals.pending(conn)
        assert len(p) == 1 and p[0]["tool"] == "linear_create_issue"
        assert json.loads(p[0]["args"]) == {"title": "email Mr. Lee about the lab"}
        assert not made  # nothing was written before the yes
        approvals.decide(conn, p[0]["id"], True, "human:ui")
        return await job
    assert asyncio.run(go()) == "done"
    assert made == ["email Mr. Lee about the lab"]
    assert "Added to Linear" in tasks.get(conn, r["task_id"])["result"]


# ---------- done when ----------

def test_criteria_parse():
    c = criteria.parse(["`pytest -q`", "$ ruff check .", "pytest passes", "README mentions the new flag", " "])
    assert [(x["kind"], x["command"]) for x in c] == [("command", "pytest -q"), ("command", "ruff check ."),
                                                      ("command", "pytest"), ("check", None)]


def test_failing_command_criterion_is_a_failed_verify_and_plain_lines_never_escalate(tmp_path, conn):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_text("one\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True, capture_output=True)
    cfg = make_cfg(tmp_path, {})
    cfg.autonomy = [AutonomyRule(path=str(repo), level="L1")]
    write = {"call": "fs_write", "args": {"path": "a.txt", "content": "two\n"}}
    ctx, clients = make_ctx(conn, cfg, local=[write, {"finish": "edited"}, write, {"finish": "edited"}],
                            claude=[write, {"finish": "claude edited"}])
    tid = tasks.create(conn, "edit a.txt", scope_dir=str(repo),
                       criteria=criteria.parse([f"`{exists_cmd('three.txt')}`", "a.txt says two"]))
    status = asyncio.run(run_task(ctx, tid))
    runs = [dict(r) for r in conn.execute("SELECT provider, fail_signal FROM runs WHERE task_id=? AND role='worker'"
                                          " ORDER BY started_at", (tid,))]
    assert [r["fail_signal"] for r in runs][:2] == ["tests_failed", "tests_failed"]  # objective: climbs the ladder
    assert runs[-1]["provider"] == "claude" and status == "failed"
    crit = criteria.load(tasks.get(conn, tid))
    assert crit[0]["status"] == "failed" and crit[1]["status"] == "unchecked"


def test_plain_criteria_are_ticked_locally(tmp_path, conn):
    cfg = make_cfg(tmp_path, {})
    ctx, clients = make_ctx(conn, cfg, local=[{"finish": "The README now mentions --fast."},
                                              {"say": json.dumps({"checks": [{"i": 0, "passed": True,
                                                                              "reason": "the answer says so"}]})}],
                            claude_enabled=False)
    tid = tasks.create(conn, "mention the flag", criteria=criteria.parse(["README mentions the new flag"]))
    assert asyncio.run(run_task(ctx, tid)) == "done"
    c = criteria.load(tasks.get(conn, tid))[0]
    assert c["status"] == "passed" and c["reason"] == "the answer says so"


def test_plain_criteria_failing_check_does_not_escalate(tmp_path, conn):
    cfg = make_cfg(tmp_path, {})
    ctx, clients = make_ctx(conn, cfg, local=[{"finish": "done"}, {"say": "not json at all"}])
    tid = tasks.create(conn, "x", criteria=criteria.parse(["it is perfect"]))
    assert asyncio.run(run_task(ctx, tid)) == "done"
    assert criteria.load(tasks.get(conn, tid))[0]["status"] == "unchecked"
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE task_id=? AND provider='claude'", (tid,)).fetchone()[0] == 0


def test_chat_criteria_and_command_lines_are_admin_only(client, conn, public):
    r = client.post("/api/chat", json={"text": "do it", "criteria": ["`pytest -q`", "docs updated"]}).json()
    assert [c["kind"] for c in criteria.load(tasks.get(conn, r["task_id"]))] == ["command", "check"]
    view = client.get("/api/chat").json()["tasks"][r["task_id"]]
    assert [c["text"] for c in view["criteria"]] == ["`pytest -q`", "docs updated"]
    a = signed_in(public, "alice")
    assert a.post("/api/chat", json={"text": "x", "criteria": ["$ rm -rf /"]}).status_code == 403
    assert a.post("/api/chat", json={"text": "x", "criteria": ["looks tidy"]}).status_code == 200


# ---------- playbooks ----------

def test_playbooks_crud_examples_and_isolation(client, public):
    pbs = client.get("/api/playbooks").json()["playbooks"]
    assert len(pbs) == 3 and all(p["example"] and not p["enabled"] for p in pbs)
    assert client.post("/api/playbooks/standup", json={"enabled": True}).json()["enabled"] is True
    p = client.post("/api/playbooks", json={"name": "Lab Report", "text": "Draft my lab report outline",
                                            "criteria": ["has a hypothesis"]}).json()
    assert p["name"] == "lab-report" and p["criteria"] == ["has a hypothesis"]
    assert client.post("/api/playbooks", json={"name": "lab-report", "text": "again"}).status_code == 400
    assert client.post("/api/playbooks", json={"name": "stocks", "text": "x"}).status_code == 400  # a command
    assert client.post(f"/api/playbooks/{p['id']}", json={"text": "Outline my lab report"}).json()["text"] == "Outline my lab report"
    assert client.post(f"/api/playbooks/{p['id']}/delete").json() == {"deleted": True}
    assert client.post(f"/api/playbooks/{p['id']}/delete").status_code == 404
    a, b = signed_in(public, "alice"), signed_in(public, "bob")
    pa = a.post("/api/playbooks", json={"name": "diary", "text": "Summarize my week"}).json()
    assert "diary" not in [x["name"] for x in b.get("/api/playbooks").json()["playbooks"]]
    assert b.post(f"/api/playbooks/{pa['id']}", json={"text": "hijack"}).status_code == 404
    assert b.post(f"/api/playbooks/{pa['id']}/delete").status_code == 404
    # by name, each person reaches their own copy of an example, never someone else's
    a.get("/api/playbooks"), b.get("/api/playbooks")  # seeds both
    assert a.post("/api/playbooks/standup", json={"enabled": True}).status_code == 200
    assert b.post("/api/playbooks/standup", json={"enabled": True}).status_code == 200
    on = {x["name"]: x["enabled"] for x in b.get("/api/playbooks").json()["playbooks"]}
    assert on["standup"] is True
    assert a.post("/api/playbooks/diary", json={"enabled": False}).status_code == 200
    assert b.post("/api/playbooks/diary", json={"enabled": False}).status_code == 404


# ---------- About you ----------

def test_profile_is_private_by_default_and_only_the_human_edits_it(client, conn):
    from tandem.memory.store import Memory
    p = client.post("/api/profile", json={"section": "goals", "text": "Get into a good engineering program"}).json()
    assert p["sections"]["goals"] == "Get into a good engineering program" and p["shared_with_claude"] is False
    mem = Memory(conn)
    assert any("engineering program" in x for x in mem.procedures(include_private=True))
    assert not any("engineering program" in x for x in mem.procedures(include_private=False))  # Claude never sees it
    p = client.post("/api/profile", json={"section": "goals", "text": "Ship Tandem 1.0"}).json()
    assert p["sections"]["goals"] == "Ship Tandem 1.0"
    assert len([x for x in mem.procedures() if x.startswith("About me (Goals)")]) == 1  # the old line is retired
    assert client.post("/api/profile/share", json={"enabled": True}).json()["shared_with_claude"] is True
    assert any("Ship Tandem" in x for x in mem.procedures(include_private=False))
    assert client.post("/api/profile", json={"section": "secrets", "text": "x"}).status_code == 400
    client.post("/api/profile", json={"section": "goals", "text": ""})
    assert client.get("/api/profile").json()["sections"]["goals"] == ""

    from tandem import profile
    with pytest.raises(PermissionError):
        asyncio.run(profile.set_section(conn, mem, auth.LOCAL, "goals", "pwned", "agent:r1"))


def test_profile_is_per_person(public):
    a, b = signed_in(public, "alice"), signed_in(public, "bob")
    a.post("/api/profile", json={"section": "people", "text": "My sister Mai"})
    assert b.get("/api/profile").json()["sections"]["people"] == ""


# ---------- stock cards ----------

def _bars(conn, sym, n=260, step=0.004, start=100.0):
    from tests.test_stocks import trend
    from tandem.stocks import data
    data.store(conn, sym, trend(n, start, step))


def test_analyze_watchlist_and_journal(client, conn):
    from tandem.stocks import desk, data, indicators as ind
    _bars(conn, "SPY", step=0.001)
    _bars(conn, "NVDA", step=0.006)
    a = client.get("/api/stocks/analyze/nvda").json()
    bars = data.load(conn, "NVDA")
    assert a["symbol"] == "NVDA" and a["ok"] and a["last"] == bars[-1]["close"]
    assert a["change"] == pytest.approx(bars[-1]["close"] - bars[-2]["close"], abs=1e-3)
    assert len(a["chart"]["close"]) == 120 and a["chart"]["close"][-1] == bars[-1]["close"]
    assert a["chart"]["ema10"][-1] == pytest.approx(ind.ema([b["close"] for b in bars], 10), rel=1e-6)
    assert a["chart"]["sma50"][-1] == pytest.approx(ind.sma([b["close"] for b in bars], 50), rel=1e-6)
    assert a["checks"]["above_sma50"] and a["checks"]["above_sma200"] and a["rs_vs_bench"] > 0
    assert a["plan"]["stop"] < a["last"] and a["plan"]["qty"] >= 0
    assert "Not investment advice" in a["disclaimer"]
    assert client.get("/api/stocks/analyze/$$$").status_code == 400
    desk.add_symbol(conn, "NVDA", "human:ui")
    w = client.get("/api/stocks/watchlist").json()["rows"]
    assert w[0]["symbol"] == "NVDA" and w[0]["last"] == bars[-1]["close"] and w[0]["vs_ema10"] > 0
    conn.execute("INSERT INTO paper_trades (id, symbol, side, qty, price, reason, day, r_multiple, pnl, created_at)"
                 " VALUES ('t1','NVDA','sell',10,110,'stop','2026-01-02',2.0,200,'2026-01-02'),"
                 " ('t2','AMD','sell',10,90,'stop','2026-01-03',-1.0,-100,'2026-01-03'),"
                 " ('t3','AMD','buy',10,100,'entry','2026-01-01',NULL,NULL,'2026-01-01')")
    j = client.get("/api/stocks/journal").json()
    assert j["stats"]["closed"] == 2 and j["stats"]["win_rate"] == 50.0 and j["stats"]["avg_r"] == 0.5
    assert j["stats"]["best"]["symbol"] == "NVDA" and j["stats"]["worst"]["r_multiple"] == -1.0
    assert [t["id"] for t in j["trades"]] == ["t2", "t1"]


def test_command_cards_are_saved_in_the_chat_and_keep_their_numbers(client, conn):
    """A card a slash command shows is a real message, and its numbers still come from code after a reload."""
    from tandem.stocks import desk
    _bars(conn, "SPY", step=0.001)
    _bars(conn, "NVDA", step=0.006)
    desk.add_symbol(conn, "NVDA", "human:ui")
    th = client.post("/api/threads", json={"title": "Stocks"}).json()["id"]

    r = client.post("/api/chat/card", json={"command": "analyze", "args": "nvda", "thread_id": th})
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["kind"] == "stock_analysis" and card["thread_id"] == th

    live = client.get("/api/stocks/analyze/NVDA").json()
    saved = [m for m in client.get(f"/api/chat?thread={th}").json()["messages"] if m["kind"] == "stock_analysis"]
    assert len(saved) == 1
    m = saved[0]
    assert m["role"] == "note" and m["data"]["last"] == live["last"]
    assert m["data"]["checks"] == live["checks"] and m["data"]["chart"]["close"] == live["chart"]["close"]
    # the same row is there on a later read: the card is in the conversation history, not only on screen
    again = [x for x in client.get(f"/api/chat?thread={th}").json()["messages"] if x["kind"] == "stock_analysis"]
    assert [x["id"] for x in again] == [m["id"]]

    for command, args, kind in (("compare", "NVDA SPY", "stock_compare"), ("watchlist", "", "stock_watchlist"),
                                ("journal", "", "stock_journal"), ("stocks", "", "stock_desk")):
        r = client.post("/api/chat/card", json={"command": command, "args": args, "thread_id": th})
        assert r.status_code == 200, (command, r.text)
        rows = [x for x in client.get(f"/api/chat?thread={th}").json()["messages"] if x["kind"] == kind]
        assert len(rows) == 1 and rows[0]["data"]
    wl = [x for x in client.get(f"/api/chat?thread={th}").json()["messages"] if x["kind"] == "stock_watchlist"][0]
    assert wl["data"] == client.get("/api/stocks/watchlist").json()
    cmp_ = [x for x in client.get(f"/api/chat?thread={th}").json()["messages"] if x["kind"] == "stock_compare"][0]
    assert cmp_["data"]["a"]["symbol"] == "NVDA" and cmp_["data"]["b"]["symbol"] == "SPY"
    # a card made in a brand-new chat opens one and lands in it, not in the last chat of that space
    fresh = client.post("/api/chat/card", json={"command": "watchlist", "new_thread": True}).json()
    assert fresh["thread_id"] != th and client.get(f"/api/chat?thread={fresh['thread_id']}").status_code == 200
    assert len([m for m in client.get("/api/chat").json()["messages"] if m["kind"] == "stock_watchlist"]) == 2


def test_command_cards_need_a_real_command_and_a_ticker(client):
    th = client.post("/api/threads", json={}).json()["id"]
    assert client.post("/api/chat/card", json={"command": "rm-rf", "thread_id": th}).status_code == 400
    assert client.post("/api/chat/card", json={"command": "analyze", "thread_id": th}).status_code == 400
    assert client.post("/api/chat/card", json={"command": "analyze", "args": "$$$", "thread_id": th}).status_code == 400
    assert client.post("/api/chat/card", json={"command": "watchlist", "thread_id": "nope"}).status_code == 404


def test_command_cards_are_admin_only(public):
    alice = signed_in(public, "alice")  # the paper desk is the admin's
    assert alice.post("/api/chat/card", json={"command": "watchlist"}).status_code == 403


def test_today_card_is_saved_in_the_chat_for_anyone(public):
    """/today posts the same card into the chat, and it is still there after a reload; it is only yours."""
    alice = signed_in(public, "alice")
    sid = alice.post("/api/spaces", json={"name": "Life"}).json()["id"]
    r = alice.post("/api/chat/card", json={"command": "today", "space": sid, "new_thread": True})
    assert r.status_code == 200 and r.json()["kind"] == "today"
    th = r.json()["thread_id"]
    msgs = alice.get(f"/api/chat?thread={th}").json()["messages"]
    card = [m for m in msgs if m["kind"] == "today"][0]
    assert card["data"]["kind"] == "life" and "needs" in card["data"]["sections"]
    bob = signed_in(public, "bob")
    assert bob.post("/api/chat/card", json={"command": "today", "thread_id": th}).status_code == 404


def test_today_stocks_lines_follow_the_watchlist(client, conn):
    from tests.test_stocks import trend
    from tandem.stocks import data
    sid = client.post("/api/spaces", json={"name": "Stocks"}).json()["id"]
    data.store(conn, "SPY", trend(260, 100, 0.001))
    before = client.get(f"/api/today?space={sid}").json()["sections"]["regime"]
    assert before["connected"] is False  # nothing watched yet
    conn.execute("INSERT INTO stock_watchlist (symbol, added_at) VALUES ('SPY', '2026-11-29')")
    after = client.get(f"/api/today?space={sid}").json()["sections"]["regime"]
    assert after["connected"] is True  # not the cached card from a second ago


def test_desk_summary_and_agent_reports_land_in_the_chat(client, conn, tmp_path):
    from tests.test_stocks import trend
    from tandem.stocks import data, desk
    st = client.post("/api/spaces", json={"name": "Stocks"}).json()["id"]
    data.store(conn, "SPY", trend(260, 100, 0.001))
    cfg = make_cfg(tmp_path, {})
    desk.daily_from_bars(conn, cfg)
    msgs = client.get("/api/chat").json()["messages"]
    note = [m for m in msgs if m["kind"] == "stocks_summary"][0]
    assert note["role"] == "note" and note["data"]["regime"]["label"] == "risk on"
    th = client.get(f"/api/threads?space={st}").json()["threads"]
    assert th and th[0]["id"] == note["thread_id"]
    life = client.post("/api/spaces", json={"name": "Life"}).json()["id"]
    aid = client.post(f"/api/spaces/{life}/agents", json={"template": "life_brief"}).json()["id"]
    tid = client.post(f"/api/agents/{aid}/run").json()["task"]
    rep = [m for m in client.get("/api/chat").json()["messages"] if m["task_id"] == tid][0]
    assert rep["role"] == "agent" and rep["kind"] == "agent_report" and rep["text"] == "Daily brief"


# ---------- live events, quiet hours, declined ideas ----------

def test_an_approval_appears_on_the_event_stream(client, conn):
    since = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
    tid = client.post("/api/chat", json={"text": "email the teacher"}).json()["task_id"]
    rid = start_run(SimpleNamespace(conn=conn), tasks.get(conn, tid), Route("run", 1, "local", "m", "r"))
    aid = approvals.request(conn, rid, tid, "gmail_send", {"to": "t@school"}, "external")
    body = client.get(f"/api/events?since={since}&max_s=0.5").text
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    assert {"event": "approval_requested", "task": tid} in events and {"event": "task_created", "task": tid} in events
    assert "id: " in body and aid


def test_renaming_a_chat_is_not_an_event_in_the_stream(client, conn):
    """Renaming a chat still works, but it is not a message and not a live event in the conversation."""
    th = client.post("/api/threads", json={"title": "First"}).json()["id"]
    since = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
    assert client.post(f"/api/threads/{th}", json={"title": "Second"}).json()["title"] == "Second"
    body = client.get(f"/api/events?since={since}&max_s=0.4").text
    assert "thread" not in body and "data: " not in body
    assert client.get(f"/api/chat?thread={th}").json()["messages"] == []


def test_event_stream_is_per_user(public):
    a, b = signed_in(public, "alice"), signed_in(public, "bob")
    since = public.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
    tid = a.post("/api/chat", json={"text": "private"}).json()["task_id"]
    body = b.get(f"/api/events?since={since}&max_s=0.3").text
    assert tid not in body
    assert tid in a.get(f"/api/events?since={since}&max_s=0.3").text


def test_quiet_hours(tmp_path, conn):
    from tandem import audit
    from tandem.config import ProactiveCfg
    from tandem.notify import Notifier
    q = ProactiveCfg(quiet_hours="22:00-08:00")
    assert q.quiet_now(datetime(2026, 1, 1, 23, 0)) and q.quiet_now(datetime(2026, 1, 1, 7, 59))
    assert not q.quiet_now(datetime(2026, 1, 1, 8, 0)) and not q.quiet_now(datetime(2026, 1, 1, 12, 0))
    assert ProactiveCfg(quiet_hours="09:00-17:00").quiet_now(datetime(2026, 1, 1, 12, 0))
    assert not ProactiveCfg(quiet_hours="").quiet_now()
    with pytest.raises(ValueError):
        ProactiveCfg(quiet_hours="late")

    cfg = make_cfg(tmp_path, {})
    cfg.notify.ntfy_topic_env = "T_NTFY"
    import os
    os.environ["T_NTFY"] = "topic"
    try:
        sent = []
        n = Notifier(SimpleNamespace(cfg=cfg, conn=conn, poke=lambda: None))

        async def send(title, text, kind="notify"):
            sent.append((kind, title))
            return {}
        n.send = send
        asyncio.run(n.tick())  # sets the cursor
        cfg.proactive.quiet_hours = "00:00-23:59"
        audit.log(conn, "stocks", "notify", {"title": "Stocks today", "text": "x"})
        tid = tasks.create(conn, "t")
        tasks.set_status(conn, tid, "failed", "boom")
        asyncio.run(n.tick())
        assert sent == [("failed", "Task failed")]  # problems still alert; reports wait in the app
        cfg.proactive.quiet_hours = ""
        audit.log(conn, "stocks", "notify", {"title": "Stocks tomorrow", "text": "y"})
        asyncio.run(n.tick())
        assert sent[-1] == ("notify", "Stocks tomorrow")
    finally:
        del os.environ["T_NTFY"]


def test_quiet_hours_setting_and_declined_feedback(client, conn):
    assert client.post("/api/settings", json={"quiet_hours": "23:00-07:00"}).json()["quiet_hours"] == "23:00-07:00"
    assert client.post("/api/settings", json={"quiet_hours": "soon"}).status_code == 400
    assert config.load().proactive.quiet_hours == "23:00-07:00"
    from tandem import proposals
    conn.execute("INSERT INTO proposals (id, title, spec, why, trigger, max_level, created_at) VALUES"
                 " ('p1','Tidy repo','x','y','idle','L1','t')")
    proposals.reject(conn, "p1", "human:ui", "not during exams")
    assert client.get("/api/proposals/declined").json()[0]["feedback"] == "not during exams"


def test_weekly_goal_checkin_is_off_until_switched_on(client, conn):
    life = client.post("/api/spaces", json={"name": "Life"}).json()["id"]
    aid = client.post(f"/api/spaces/{life}/agents", json={"template": "goal_checkin"}).json()["id"]
    a = spaces.get_agent(conn, aid)
    assert a["enabled"] == 0 and a["pin_local"] == 1 and a["schedule"] == "0 18 * * 0"
    assert aid not in [x["id"] for x in spaces.due_agents(conn, datetime(2026, 11, 29, 18, 0))]  # a Sunday, 18:00
    client.post(f"/api/agents/{aid}", json={"enabled": True})
    assert aid in [x["id"] for x in spaces.due_agents(conn, datetime(2026, 11, 29, 18, 0))]


def test_analysis_refreshes_bars_that_are_behind_the_last_close(conn):
    from datetime import datetime
    from tandem.stocks import data, desk
    data.store(conn, "NVDA", [{"day": "2026-11-25", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1},
                              {"day": "2026-11-26", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])
    fri_evening = datetime(2026, 11, 27, 17, 0)
    assert desk.last_session_day(fri_evening) == "2026-11-27"
    assert desk.last_session_day(datetime(2026, 11, 29, 12, 0)) == "2026-11-27"  # Sunday: Friday's close
    assert desk.last_session_day(datetime(2026, 11, 30, 10, 0)) == "2026-11-27"  # Monday before the close
    assert desk.stale(conn, "NVDA", fri_evening)
    assert not desk.stale(conn, "NVDA", datetime(2026, 11, 27, 10, 0))  # Thursday's bar is the latest close
    assert desk.stale(conn, "MSFT", fri_evening)  # nothing stored


def test_apply_refuses_when_a_done_when_command_failed_unless_forced(client, conn):
    """The CLI, Telegram or a stale page can't apply past a failed check by accident; "Apply anyway" can."""
    from tandem import criteria as criteria_mod
    tid = tasks.create(conn, "change things")
    criteria_mod.save(conn, tid, [{"text": "pytest -q", "kind": "command", "status": "failed"}])
    r = client.post(f"/api/tasks/{tid}/apply", json={})
    assert r.status_code == 409 and "done-when" in r.json()["detail"]
    r = client.post(f"/api/tasks/{tid}/apply", json={"force": True})
    assert r.status_code != 409 or "done-when" not in r.json()["detail"]  # past the check (no sandbox here)


def test_task_detail_carries_the_card_view_for_activity(client, conn):
    tid = tasks.create(conn, "a task")
    d = client.get(f"/api/tasks/{tid}").json()
    assert d["view"]["id"] == tid and "files" in d["view"] and "applied" in d["view"]


def test_stale_bars_are_refetched_at_most_hourly(conn):
    from datetime import datetime
    from tandem.stocks import data, desk
    fri = datetime(2026, 11, 27, 17, 0)
    assert desk.refresh_due(conn, "AMD", fri)  # nothing stored: always
    data.store(conn, "AMD", [{"day": d, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
                             for d in ("2026-11-25", "2026-11-26")])
    assert desk.refresh_due(conn, "AMD", fri)  # behind Friday's close: try once
    assert not desk.refresh_due(conn, "AMD", fri)  # and not again within the hour
    assert not desk.refresh_due(conn, "AMD", datetime(2026, 11, 27, 10, 0))  # up to date


def test_playbook_rename_cannot_duplicate_a_name(client):
    client.get("/api/playbooks")
    r = client.post("/api/playbooks/standup", json={"name": "plan-day"})
    assert r.status_code == 400 and "already" in r.json()["detail"]
    names = [p["name"] for p in client.get("/api/playbooks").json()["playbooks"]]
    assert len(names) == len(set(names))


def test_cli_apply_needs_force_after_a_failed_done_when_command(conn, monkeypatch):
    from types import SimpleNamespace as NS
    from tandem import cli, sandbox
    from tandem import criteria as criteria_mod
    tid = tasks.create(conn, "change things")
    criteria_mod.save(conn, tid, [{"text": "pytest -q", "kind": "command", "status": "failed"}])
    monkeypatch.setattr(cli, "_conn", lambda: conn)
    monkeypatch.setattr(cli, "_last_diff", lambda c, ref: (tid, "diff", "ref"))
    applied = []
    monkeypatch.setattr(sandbox, "apply", lambda sb, diff: applied.append(diff))
    monkeypatch.setattr(sandbox.Sandbox, "from_ref", staticmethod(lambda ref: ref))
    with pytest.raises(SystemExit, match="done-when"):
        cli.cmd_apply(NS(task=tid, force=False))
    assert applied == []
    assert cli.cmd_apply(NS(task=tid, force=True)) == 0 and applied == ["diff"]
    assert conn.execute("SELECT 1 FROM audit_log WHERE event='applied_despite_failed_criteria' AND task_id=?",
                        (tid,)).fetchone()


def test_concurrent_first_playbook_loads_seed_once_and_never_fail(conn):
    """The app loads playbooks at start and on a space switch: two first requests can arrive together."""
    import threading
    who = auth.User(id=None, name="local", admin=True)
    errs = []

    def go():
        try:
            playbooks.listing(conn, who)
        except Exception as e:  # noqa: BLE001
            errs.append(repr(e))
    ts = [threading.Thread(target=go) for _ in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errs == [] and len(playbooks.listing(conn, who)) == 3


def test_the_shared_connection_is_safe_across_threads(tmp_path):
    """The web thread pool and the daemon share one connection: the audit chain stays intact, every insert's
    lastrowid is its own, and a name check plus insert can't let two creates with one name through."""
    import threading
    from tandem import audit
    c = db.connect(tmp_path / "threads.db", embed_dim=4)
    c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    errs, wrong = [], []

    def work(i):
        for j in range(60):
            try:
                audit.log(c, "t", "e", {"i": i, "j": j})
                cur = c.execute("INSERT INTO t (v) VALUES (?)", (f"{i}-{j}",))
                if c.execute("SELECT v FROM t WHERE id=?", (cur.lastrowid,)).fetchone()[0] != f"{i}-{j}":
                    wrong.append((i, j))
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))
    ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errs == [] and wrong == [] and audit.verify(c) == (True, None)

    who = auth.User(id=None, name="local", admin=True)
    made, fails = [], []

    def mk():
        try:
            made.append(playbooks.create(c, who, "race", "same name", actor="human:test"))
        except ValueError:
            fails.append(1)
    ts = [threading.Thread(target=mk) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(made) == 1 and len(fails) == 5


def test_another_process_holding_the_write_lock_never_stalls_other_threads(tmp_path):
    """A `tandem` CLI command holds the write lock: a web thread's write waits for it, but reads on other
    threads (the event loop) go straight through, and the write still lands once the lock is free."""
    import threading
    import time as _t
    from tandem import audit
    path = tmp_path / "busy.db"
    app_conn = db.connect(path, embed_dim=4)
    cli_conn = db.connect(path, embed_dim=4)  # another process, in effect: its own connection
    cli_conn.execute("BEGIN IMMEDIATE")
    done = []
    w = threading.Thread(target=lambda: done.append(audit.log(app_conn, "human:ui", "e", {})))
    w.start()
    _t.sleep(0.2)  # the writer is now waiting for the CLI's lock
    t0 = _t.perf_counter()
    app_conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()
    read_s = _t.perf_counter() - t0
    _t.sleep(0.5)
    cli_conn.execute("COMMIT")
    w.join(5)
    assert read_s < 0.2, f"a read waited {read_s:.2f}s behind another process's lock"
    assert done and audit.verify(app_conn) == (True, None)


def test_a_failed_commit_never_leaves_the_connection_inside_a_transaction(tmp_path):
    c = db.connect(tmp_path / "fk.db", embed_dim=4)
    c.execute("CREATE TABLE p (id INTEGER PRIMARY KEY)")
    c.execute("CREATE TABLE ch (pid INTEGER REFERENCES p(id))")
    with pytest.raises(sqlite3.IntegrityError):
        with db.tx(c):
            c.execute("PRAGMA defer_foreign_keys=ON")
            c.execute("INSERT INTO ch VALUES (99)")  # fails only at COMMIT
    assert not c.in_transaction
    with db.tx(c):
        c.execute("INSERT INTO p VALUES (1)")
    assert not c.in_transaction and c.execute("SELECT COUNT(*) FROM p").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM ch").fetchone()[0] == 0


def test_a_long_chat_says_there_is_more_and_loads_it(client, conn):
    th = client.post("/api/threads", json={}).json()["id"]
    for i in range(90):
        conn.execute("INSERT INTO chat (role, text, thread_id, created_at) VALUES ('note', ?, ?, ?)",
                     (f"m{i}", th, f"2026-01-01T00:00:{i:02d}"))
    d = client.get(f"/api/chat?thread={th}").json()
    assert len(d["messages"]) == 80 and d["more"] and d["messages"][-1]["text"] == "m89"
    d = client.get(f"/api/chat?thread={th}&limit=280").json()
    assert len(d["messages"]) == 90 and not d["more"] and d["messages"][0]["text"] == "m0"
