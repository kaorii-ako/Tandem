import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from evals.harness import make_cfg, make_ctx
from tandem import config, db, permissions, spaces, tasks
from tandem.agent.loop import run_task
from tandem.memory.consolidate import consolidate
from tandem.memory.store import ANY, Memory
from tandem.tools.builtin import default_registry


@pytest.fixture
def sconn(tmp_path):
    return db.connect(tmp_path / "sp.db", embed_dim=4)


def test_spaces_validate(sconn, tmp_path):
    sid = spaces.create_space(sconn, "School", "human:test", accounts=["google"], alert_events=["approval"])
    assert spaces.get_space(sconn, "school")["id"] == sid  # by name, any case
    for bad in [dict(name="School"), dict(name=""), dict(name="X", accounts=["myspace"]),
                dict(name="Y", alert_events=["everything"]), dict(name="Z", scope_dir=str(tmp_path / "nope"))]:
        with pytest.raises(ValueError):
            spaces.create_space(sconn, actor="human:test", **bad)


def test_agent_from_template_and_from_scratch(sconn):
    sid = spaces.create_space(sconn, "School", "human:test")
    aid = spaces.create_agent(sconn, sid, "human:test", template="school_brief")
    a = spaces.get_agent(sconn, aid)
    assert a["name"] == "School deadline brief" and a["schedule"] == "30 6 * * 1-5" and a["pin_local"] == 1
    assert "classroom_coursework" in a["tools"]
    assert set(spaces.get_space(sconn, sid)["accounts"]) == {"google", "linear", "notion"}
    with pytest.raises(ValueError):
        spaces.create_agent(sconn, sid, "human:test", template="school_brief")  # same name twice
    mine = spaces.create_agent(sconn, sid, "human:test", name="Essay helper", instructions="Proofread my essay.",
                               tools=["memory_search"], schedule="")
    assert spaces.get_agent(sconn, mine)["tools"] == ["memory_search"]
    for bad in [dict(name="x"), dict(template="nope"), dict(name="y", instructions="z", schedule="every day")]:
        with pytest.raises(ValueError):
            spaces.create_agent(sconn, sid, "human:test", **bad)


def test_every_template_names_real_tools(tmp_path):
    from tandem.connectors import connector_tools
    cfg = make_cfg(tmp_path, {})
    names = set(default_registry(cfg).tools) | {t.name for t in connector_tools(cfg)}
    for key, t in spaces.TEMPLATES.items():
        assert set(t["tools"]) <= names, (key, set(t["tools"]) - names)


def test_agent_run_is_a_task_limited_to_its_tools(sconn, tmp_path):
    sid = spaces.create_space(sconn, "Dev", "human:test")
    aid = spaces.create_agent(sconn, sid, "human:test", template="dev_watcher")
    tid = spaces.run_agent(sconn, aid, "human:test")
    t = tasks.get(sconn, tid)
    assert (t["space_id"], t["agent_id"], t["source"]) == (sid, aid, "agent")
    assert "failing CI runs" in t["spec"] and t["tools"] == spaces.TEMPLATES["dev_watcher"]["tools"]
    cfg = make_cfg(tmp_path, {})
    offered = {x.name for x in default_registry(cfg).offered(cfg, t)}
    assert offered == {"memory_search", "memory_note"}  # connector tools come from connectors, not built-ins
    fs_write = default_registry(cfg).tools["fs_write"]
    assert permissions.decide(cfg, t, fs_write).verdict == "deny"


def test_space_memory_is_isolated(sconn, tmp_path):
    school = spaces.create_space(sconn, "School", "human:test")
    dev = spaces.create_space(sconn, "Dev", "human:test")
    mem = Memory(sconn)

    async def go():
        await mem.add("semantic", "Math exam is on Friday", "user", "t", untrusted=False, space_id=school)
        await mem.add("semantic", "Friday deploy freeze", "user", "t", untrusted=False, space_id=dev)
        await mem.add("semantic", "Friday I wake up at 6", "user", "t", untrusted=False)
        await mem.add("procedural", "Answer in Thai for school things", "user", "t", untrusted=False, space_id=school)
        return ([m["content"] for m in await mem.search("Friday", 10, space_id=school)],
                [m["content"] for m in await mem.search("Friday", 10, space_id=None)],
                len(await mem.search("Friday", 10, space_id=ANY)))
    in_school, unscoped, everything = asyncio.run(go())
    assert set(in_school) == {"Math exam is on Friday", "Friday I wake up at 6"}
    assert unscoped == ["Friday I wake up at 6"] and everything == 3
    assert mem.procedures(space_id=school) == ["Answer in Thai for school things"]
    assert mem.procedures(space_id=dev) == [] and mem.procedures(space_id=None) == []


def test_agent_notes_land_in_its_space(sconn, tmp_path):
    sid = spaces.create_space(sconn, "Life", "human:test")
    aid = spaces.create_agent(sconn, sid, "human:test", name="Notes", instructions="Remember my dentist is on the 3rd.",
                              tools=["memory_note"], schedule="")
    tid = spaces.run_agent(sconn, aid, "human:test")
    cfg = make_cfg(tmp_path, {})
    ctx, _ = make_ctx(sconn, cfg, local=[{"call": "memory_note", "args": {"content": "dentist on the 3rd"}},
                                         {"finish": "noted"}])
    assert asyncio.run(run_task(ctx, tid)) == "done"
    notes = sconn.execute("SELECT content, space_id FROM memories ORDER BY created_at").fetchall()
    assert all(n["space_id"] == sid for n in notes) and any("dentist" in n["content"] for n in notes)


def test_scheduled_agents_fire(sconn, tmp_path):
    from tandem.scheduler import Scheduler
    sid = spaces.create_space(sconn, "Stocks", "human:test")
    on = spaces.create_agent(sconn, sid, "human:test", template="stocks_screener", schedule="40 16 * * 1-5")
    off = spaces.create_agent(sconn, sid, "human:test", name="Off", instructions="x", schedule="40 16 * * 1-5")
    spaces.update_agent(sconn, off, "human:test", enabled=False)
    d = SimpleNamespace(cfg=make_cfg(tmp_path, {}), conn=sconn)
    made = Scheduler(d).tick_cron(datetime(2026, 11, 27, 16, 40))  # a Friday
    assert [tasks.get(sconn, t)["agent_id"] for t in made] == [on]
    assert Scheduler(d).tick_cron(datetime(2026, 11, 28, 16, 40)) == []  # Saturday
    spaces.archive_space(sconn, sid, "human:test")
    assert Scheduler(d).tick_cron(datetime(2026, 11, 30, 16, 40)) == []


def test_agent_reports_and_space_alert_rules(sconn, tmp_path, monkeypatch):
    from tandem.notify import Notifier
    monkeypatch.setenv("TG", "t")
    cfg = make_cfg(tmp_path, {})
    cfg.notify.telegram_token_env, cfg.notify.telegram_chat_id = "TG", "1"
    sent = []

    def handler(req):
        sent.append(json.loads(req.content)["text"])
        return httpx.Response(200, json={"ok": True})
    nt = Notifier(SimpleNamespace(cfg=cfg, conn=sconn), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(nt.tick())
    quiet = spaces.create_space(sconn, "Quiet", "human:test", alert_events=["approval"])
    life = spaces.create_space(sconn, "Life", "human:test")
    aid = spaces.create_agent(sconn, life, "human:test", template="life_brief")
    t1 = spaces.run_agent(sconn, aid, "human:test")
    tasks.set_status(sconn, t1, "done", "3 meetings today; reply to Mai about Saturday.")
    t2 = tasks.create(sconn, "quiet failure", space_id=quiet)
    tasks.set_status(sconn, t2, "failed", "boom")
    asyncio.run(nt.tick())
    assert len(sent) == 1 and sent[0].startswith("Daily brief") and "reply to Mai" in sent[0]


def test_consolidation_never_merges_across_spaces(sconn, tmp_path):
    a = spaces.create_space(sconn, "A", "human:test")
    b = spaces.create_space(sconn, "B", "human:test")
    mem = Memory(sconn)

    async def go():
        for sid in (a, b, a):
            await mem.add("semantic", "same words", "user", "t", untrusted=False, space_id=sid)
        return await consolidate(sconn, make_cfg(tmp_path, {}), None)
    stats = asyncio.run(go())
    assert stats["merged"] == 1
    live = sconn.execute("SELECT space_id FROM memories WHERE superseded_by IS NULL").fetchall()
    assert sorted(r[0] for r in live) == sorted([a, b])


def test_team_steps_stay_in_the_space(sconn, tmp_path):
    from tandem.teams import run_team
    sid = spaces.create_space(sconn, "Dev", "human:test")
    plan = '{"steps": [{"title": "one", "spec": "do one"}]}'
    cfg = make_cfg(tmp_path, {})
    ctx, _ = make_ctx(sconn, cfg, local=[{"finish": "done"}], claude=[{"say": plan}])
    root = tasks.create(sconn, "big job", tags=["team"], space_id=sid, tools=["memory_search"])
    assert asyncio.run(run_team(ctx, root)) == "done"
    kid = tasks.get(sconn, sconn.execute("SELECT id FROM tasks WHERE parent_id=?", (root,)).fetchone()[0])
    assert kid["space_id"] == sid and kid["tools"] == ["memory_search"]


def test_spaces_api(tmp_path):
    from tandem.web.app import create_app, token
    config.save(make_cfg(tmp_path, {}))
    conn = db.connect(embed_dim=4)
    c = TestClient(create_app(conn))
    c.headers["X-Tandem-Token"] = token()
    sid = c.post("/api/spaces", json={"name": "School", "accounts": ["google"]}).json()["id"]
    assert c.post("/api/spaces", json={"name": "School"}).status_code == 400
    assert c.post("/api/spaces", json={"name": "Bad", "accounts": ["aol"]}).status_code == 400
    aid = c.post(f"/api/spaces/{sid}/agents", json={"template": "school_brief"}).json()["id"]
    assert c.post(f"/api/spaces/{sid}/agents", json={"name": "x"}).status_code == 400
    assert c.post("/api/spaces/nope/agents", json={"template": "school_brief"}).status_code == 404
    a = c.post(f"/api/agents/{aid}", json={"schedule": "0 7 * * *", "enabled": False}).json()
    assert a["schedule"] == "0 7 * * *" and a["enabled"] == 0
    assert c.post(f"/api/agents/{aid}", json={"schedule": "soon"}).status_code == 400
    tid = c.post(f"/api/agents/{aid}/run").json()["task"]
    assert tasks.get(conn, tid)["space_id"] == sid
    listing = c.get("/api/spaces").json()
    sp = listing["spaces"][0]
    assert sp["name"] == "School" and sp["agents"][0]["id"] == aid and sp["recent"][0]["id"] == tid
    assert set(listing["templates"]) == set(spaces.TEMPLATES) and "approval" in listing["events"]
    assert c.post(f"/api/spaces/{sid}", json={"alert_events": ["approval"]}).json()["alert_events"] == ["approval"]

    r = c.post("/api/chat", json={"text": "what's due this week?", "space": "School"}).json()
    assert tasks.get(conn, r["task_id"])["space_id"] == sid
    assert c.post("/api/chat", json={"text": "x", "space": "Nowhere"}).status_code == 400
    c.post("/api/chat", json={"text": "no space here"})
    in_space = [m["text"] for m in c.get(f"/api/chat?space={sid}").json()["messages"]]
    assert in_space == ["what's due this week?"]  # each space is its own conversation
    assert [m["text"] for m in c.get("/api/chat").json()["messages"]] == ["no space here"]

    # a direct message to an agent: its own thread, its role and tool limits, filed in its space
    dm = c.post("/api/chat", json={"text": "plan tonight", "agent": aid}).json()
    t = tasks.get(conn, dm["task_id"])
    agent = spaces.get_agent(conn, aid)
    assert t["agent_id"] == aid and t["space_id"] == sid and t["tools"] == agent["tools"]
    assert "plan tonight" in t["spec"] and agent["instructions"][:40] in t["spec"]
    assert [m["text"] for m in c.get(f"/api/chat?agent={aid}").json()["messages"]] == ["plan tonight"]
    assert "plan tonight" not in [m["text"] for m in c.get(f"/api/chat?space={sid}").json()["messages"]]
    assert c.post("/api/chat", json={"text": "x", "agent": "nobody-here"}).status_code == 400
    assert c.post("/api/memory", json={"content": "Exams are in March", "space": sid}).status_code == 200
    assert c.post("/api/memory", json={"content": "Global fact"}).status_code == 200
    only = c.get(f"/api/memory?space={sid}").json()
    assert [m["content"] for m in only] == ["Exams are in March"] and only[0]["space"] == "School"
    assert len(c.get("/api/memory").json()) == 2

    assert c.post(f"/api/agents/{aid}/delete").json() == {"deleted": True}
    assert c.post(f"/api/agents/{aid}/run").status_code == 404
    assert c.post(f"/api/spaces/{sid}/archive").json() == {"archived": True}
    assert c.get("/api/spaces").json()["spaces"] == []


def test_spaces_cli(tmp_path, capsys):
    from tandem import cli
    config.save(make_cfg(tmp_path, {}))
    assert cli.main(["space", "add", "Dev", "--account", "github"]) == 0
    assert cli.main(["space", "add", "Dev"]) == 1
    assert cli.main(["agent", "add", "Dev", "--template", "dev_watcher"]) == 0
    assert cli.main(["agent", "add", "Nope", "--template", "dev_watcher"]) == 1
    out = capsys.readouterr().out
    aid = out.split("agent ")[1].split()[0]
    assert cli.main(["agent", "disable", aid]) == 0
    assert cli.main(["agent", "run", aid]) == 0
    assert cli.main(["spaces"]) == 0
    assert cli.main(["agent", "templates"]) == 0
    out = capsys.readouterr().out
    assert "CI and PR watcher" in out and "off" in out and "school_brief" in out
    assert cli.main(["agent", "remove", aid]) == 0
    assert cli.main(["space", "archive", "Dev"]) == 0


def test_every_space_has_a_starter_that_needs_no_account(sconn):
    starters = {t["space"] for t in spaces.TEMPLATES.values() if not t["accounts"]}
    assert {"School", "Dev", "Life", "Stocks"} <= starters
    sid = spaces.create_space(sconn, "Life", "human:test")
    spaces.create_agent(sconn, sid, "human:test", template="weekly_review")
    assert spaces.get_space(sconn, sid)["accounts"] == []  # a starter never asks for an account


def test_dm_ui_assets_are_served_with_the_orb_license(tmp_path):
    from tandem.web.app import create_app
    config.save(make_cfg(tmp_path, {}))
    c = TestClient(create_app(db.connect(embed_dim=4)))
    for f in ("app.js", "avatars.js", "orb.js", "vendor/thinking-orbs.js"):
        assert c.get(f"/static/{f}").status_code == 200, f
    assert "MIT" in c.get("/static/vendor/thinking-orbs.js").text[:300]
    assert "Permission is hereby granted" in c.get("/static/vendor/thinking-orbs.LICENSE").text
    # after an update the browser must not keep old CSS under new HTML: re-check static files, version the main ones
    assert c.get("/static/app.css").headers["cache-control"] == "no-cache"
    page = c.get("/app").text
    assert "/static/app.css?v=" in page and "/static/app.js?v=" in page
