import asyncio
import subprocess

import pytest
from fastapi.testclient import TestClient

from evals.harness import make_cfg
from tandem import approvals, config, killswitch, tasks
from tandem.daemon import Daemon
from tandem.models import fake
from tandem.web.app import create_app, token


@pytest.fixture
def client(conn, tmp_path):
    cfg = make_cfg(tmp_path, {})
    config.save(cfg)
    d = Daemon(cfg, conn, {"local": fake.FakeClient([fake.finish("ok")])})
    c = TestClient(create_app(conn, daemon=d))
    c.headers["X-Tandem-Token"] = token()
    return c, d


def test_dashboard_page_and_status(client):
    c, _ = client
    assert "Stop all agents" in c.get("/app").text
    assert c.get("/dashboard", follow_redirects=False).headers["location"] == "/app#tasks"
    s = c.get("/api/status").json()
    assert s["daemon"] and not s["killed"] and s["local_model"] == "fake-local"


def test_kill_and_release_from_ui(client, conn):
    c, d = client
    r = c.post("/api/kill").json()
    assert r["killed"] and r["seconds"] < 1.0 and killswitch.engaged()
    assert c.get("/api/status").json()["killed"]
    c.post("/api/kill/release")
    assert not killswitch.engaged()
    actors = [r["actor"] for r in conn.execute("SELECT actor FROM audit_log WHERE event LIKE 'kill_%'")]
    assert actors == ["human:ui", "human:ui"]


def test_new_task_validation(client, tmp_path):
    c, _ = client
    assert c.post("/api/tasks", json={"spec": "  "}).status_code == 400
    assert c.post("/api/tasks", json={"spec": "x", "scope": str(tmp_path / "nope")}).status_code == 400
    tid = c.post("/api/tasks", json={"spec": "do it", "team": True, "pin_local": True}).json()["id"]
    d = c.get(f"/api/tasks/{tid}").json()["task"]
    assert d["tags"] == ["team"] and d["pin_local"] == 1 and d["source"] == "ui"


def test_approval_decided_from_ui_is_human(client, conn):
    c, _ = client
    tid = tasks.create(conn, "x")
    conn.execute("INSERT INTO runs (id,task_id,attempt,provider,model,route_reason,started_at) VALUES ('r',?,1,'local','m','t','t')", (tid,))
    aid = approvals.request(conn, "r", tid, "email_send", {"to": "a"}, "external")
    assert len(c.get("/api/approvals").json()) == 1
    assert c.post(f"/api/approvals/{aid}", json={"approve": False, "note": "no"}).json()["status"] == "rejected"
    assert conn.execute("SELECT decided_by FROM approvals").fetchone()[0] == "human:ui"
    assert c.post(f"/api/approvals/{aid}", json={"approve": True}).status_code == 409  # already decided


def test_apply_diff_from_ui(client, conn, tmp_path):
    from evals.harness import run_def
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "a").write_text("a\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "i"], cwd=repo, check=True)
    r = asyncio.run(run_def({"spec": "w", "scope": str(repo), "autonomy": [{"path": str(repo), "level": "L1"}],
                             "local": [{"call": "fs_write", "args": {"path": "b", "content": "b\n"}}, {"finish": "ok"}]},
                            tmp_path / "x"))
    c = TestClient(create_app(r["conn"]))
    c.headers["X-Tandem-Token"] = token()
    tid = r["task"]["id"]
    assert c.post(f"/api/tasks/{tid}/apply").json()["applied"]
    assert (repo / "b").read_text() == "b\n"
    assert c.post(f"/api/tasks/{tid}/apply").status_code == 409  # already applied: git apply --check refuses


def test_audit_verify_on_demand(client):
    c, _ = client
    assert c.get("/api/audit?n=5").json()["verified"] is None
    assert c.get("/api/audit?n=5&verify=true").json()["verified"] is True
