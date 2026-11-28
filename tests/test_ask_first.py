"""Claude ask-first: Claude is used only on tasks a human said yes to."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from evals.harness import make_cfg, make_ctx
from tandem import config, db, tasks
from tandem.agent.loop import run_task
from tandem.daemon import Daemon
from tandem.models import fake
from tandem.models.gateway import ClaudeNotAllowed
from tandem.teams import run_team

PLAN = '{"steps": [{"title": "one", "spec": "do one"}]}'


def setup(tmp_path, local, claude, **kw):
    conn = db.connect(tmp_path / "t.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {"ask_first": True, **kw})
    ctx, clients = make_ctx(conn, cfg, local=local, claude=claude)
    return conn, cfg, ctx, clients


def test_default_is_ask_first():
    assert config.Config().claude.ask_first is True


def test_failing_local_task_is_held_until_a_human_allows_claude(tmp_path):
    conn, cfg, ctx, clients = setup(tmp_path, ["bad_json", "bad_json"], [{"finish": "claude did it"}])
    tid = tasks.create(conn, "hard thing")
    assert asyncio.run(run_task(ctx, tid)) == "held_for_claude"
    assert clients["claude"].calls == []
    t = tasks.get(conn, tid)
    assert "waiting for your OK" in t["result"] and tid[-8:] in t["result"]

    assert tasks.allow_claude(conn, tid, "human:test") == tid
    assert tasks.get(conn, tid)["status"] == "queued"
    ctx.gw.clients["local"] = fake.FakeClient([fake.bad_json(), fake.bad_json()])
    assert asyncio.run(run_task(ctx, tid)) == "done"
    assert len(clients["claude"].calls) == 1
    events = [r["event"] for r in conn.execute("SELECT event FROM audit_log WHERE task_id=?", (tid,))]
    assert "claude_allowed" in events


def test_forced_claude_tags_also_ask(tmp_path):
    conn, cfg, ctx, clients = setup(tmp_path, [{"finish": "x"}], [{"finish": "y"}])
    tid = tasks.create(conn, "plan the migration", tags=["planning"])
    assert asyncio.run(run_task(ctx, tid)) == "held_for_claude"
    assert clients["claude"].calls == [] and clients["local"].calls == []


def test_gateway_refuses_claude_without_the_tag(tmp_path):
    """Defence in depth: even a caller that skips the router cannot reach Claude."""
    conn, cfg, ctx, clients = setup(tmp_path, [], [{"say": "nope"}])
    tid = tasks.create(conn, "x")
    with pytest.raises(ClaudeNotAllowed):
        asyncio.run(ctx.gw.complete("claude", "fake-claude", [{"role": "user", "content": "hi"}],
                                    task=tasks.get(conn, tid), run_id="r"))
    assert clients["claude"].calls == []
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='claude_refused'").fetchone()[0] == 1


def test_only_people_grant_claude(tmp_path):
    conn = db.connect(tmp_path / "t.db", embed_dim=4)
    by_trigger = tasks.create(conn, "x", tags=["claude_ok"], actor="trigger:cron")
    by_human = tasks.create(conn, "y", tags=["claude_ok"], actor="human:ui")
    assert "claude_ok" not in tasks.get(conn, by_trigger)["tags"]
    assert "claude_ok" in tasks.get(conn, by_human)["tags"]
    with pytest.raises(PermissionError):
        tasks.allow_claude(conn, by_trigger, "agent:r1")
    private = tasks.create(conn, "z", pin_local=True)
    with pytest.raises(ValueError):
        tasks.allow_claude(conn, private, "human:cli")
    assert "claude_ok" not in tasks.get(conn, private)["tags"]


def test_team_plans_locally_until_allowed_and_steps_inherit_the_yes(tmp_path):
    local = [{"say": PLAN}, {"finish": "step done"}]
    conn, cfg, ctx, clients = setup(tmp_path, local, [{"say": PLAN}])
    root = tasks.create(conn, "team job", tags=["team"])
    assert asyncio.run(run_team(ctx, root)) == "done"
    assert clients["claude"].calls == []
    planner = conn.execute("SELECT provider, route_reason FROM runs WHERE task_id=? AND role='planner'", (root,)).fetchone()
    assert planner["provider"] == "local" and "waiting for your OK" in planner["route_reason"]

    root2 = tasks.create(conn, "team job 2", tags=["team"])
    tasks.allow_claude(conn, root2, "human:ui")
    ctx.gw.clients["local"] = fake.FakeClient([fake.finish("step done")])
    assert asyncio.run(run_team(ctx, root2)) == "done"
    assert len(clients["claude"].calls) == 1  # Claude planned
    kid = conn.execute("SELECT id FROM tasks WHERE parent_id=?", (root2,)).fetchone()["id"]
    assert "claude_ok" in tasks.get(conn, kid)["tags"]


def test_daemon_keeps_unallowed_tasks_held(tmp_path):
    conn = db.connect(tmp_path / "t.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {"ask_first": True})
    d = Daemon(cfg, conn, {"local": fake.FakeClient([]), "claude": fake.FakeClient([])})
    waiting = tasks.create(conn, "waits")
    tasks.set_status(conn, waiting, "held_for_claude", "needs Claude but waiting for your OK")
    allowed = tasks.create(conn, "allowed", tags=["claude_ok"], actor="human:cli")
    tasks.set_status(conn, allowed, "held_for_claude", "needs Claude but offline")
    assert asyncio.run(d.requeue_held()) == 1
    assert tasks.get(conn, waiting)["status"] == "held_for_claude"
    assert tasks.get(conn, allowed)["status"] == "queued"


def test_allow_claude_cli_and_api(tmp_path, conn, capsys):
    cfg = make_cfg(tmp_path, {"ask_first": True})
    config.save(cfg)
    from tandem import cli
    from tandem.web.app import create_app, token
    cli_conn = db.connect(embed_dim=cfg.local.embed_dim)
    tid = tasks.create(cli_conn, "held one")
    tasks.set_status(cli_conn, tid, "held_for_claude", "needs Claude but waiting for your OK")
    assert cli.main(["allow-claude", tid[-8:]]) == 0
    assert "queued again" in capsys.readouterr().out
    assert tasks.get(cli_conn, tid)["status"] == "queued"

    c = TestClient(create_app(cli_conn))
    c.headers["X-Tandem-Token"] = token()
    t2 = tasks.create(cli_conn, "held two")
    tasks.set_status(cli_conn, t2, "held_for_claude", "waiting")
    cid = cli_conn.execute("INSERT INTO chat (role, text, task_id, created_at) VALUES ('user','x',?,?)",
                           (t2, db.now())).lastrowid
    assert c.get("/api/chat").json()["tasks"][t2]["can_allow_claude"] is True
    assert c.get(f"/api/tasks/{t2}").json()["can_allow_claude"] is True
    assert c.post(f"/api/tasks/{t2}/allow-claude").json() == {"allowed": True, "requeued": t2}
    assert c.get(f"/api/tasks/{t2}").json()["can_allow_claude"] is False
    assert c.post("/api/tasks/nope/allow-claude").status_code == 404
    assert cid
    s = c.post("/api/settings", json={"claude_ask_first": False}).json()
    assert s["claude"]["ask_first"] is False
