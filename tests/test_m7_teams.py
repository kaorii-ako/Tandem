from conftest import exists_cmd
import asyncio
import json

from evals.harness import make_cfg, make_ctx
from tandem import db, tasks
from tandem.models import fake
from tandem.teams import board, run_team

PLAN = json.dumps({"steps": [
    {"title": "write data", "spec": "create data.txt with 3 lines"},
    {"title": "write summary", "spec": "summarize data.txt into summary.txt", "verify": exists_cmd("summary.txt")}]})


def setup(tmp_path, local, claude, **kw):
    conn = db.connect(tmp_path / "t.db", embed_dim=4)
    cfg = make_cfg(tmp_path, kw)
    ctx, clients = make_ctx(conn, cfg, local=local, claude=claude, claude_enabled=kw.get("claude_enabled", True))
    return conn, cfg, ctx, clients


def test_claude_plans_local_executes_in_shared_sandbox(tmp_path):
    local = [{"call": "fs_write", "args": {"path": "data.txt", "content": "a\nb\nc\n"}}, {"finish": "wrote data"},
             {"call": "fs_read", "args": {"path": "data.txt"}},  # sees step 1's file
             {"call": "fs_write", "args": {"path": "summary.txt", "content": "3 lines"}}, {"finish": "summarized"}]
    conn, cfg, ctx, clients = setup(tmp_path, local, [{"say": PLAN}])
    root = tasks.create(conn, "Make data and summarize it", tags=["team", "planning"])
    assert asyncio.run(run_team(ctx, root)) == "done"
    kids = conn.execute("SELECT * FROM tasks WHERE parent_id=? ORDER BY created_at", (root,)).fetchall()
    assert [k["status"] for k in kids] == ["done", "done"]
    assert all("planning" not in json.loads(k["tags"]) for k in kids)  # steps don't force Claude
    assert len(clients["claude"].calls) == 1  # Claude planned once
    runs = conn.execute("SELECT r.provider, r.role FROM runs r JOIN tasks t ON r.task_id=t.id WHERE t.parent_id=?",
                        (root,)).fetchall()
    assert {(r["provider"], r["role"]) for r in runs} == {("local", "worker")}
    read_result = [m for m in clients["local"].calls[3]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "a\nb\nc" in read_result
    diff = conn.execute("SELECT diff FROM runs WHERE task_id=? AND role='planner'", (root,)).fetchone()["diff"]
    assert "data.txt" in diff and "summary.txt" in diff


def test_pinned_team_plans_locally(tmp_path):
    local = [{"say": PLAN}, {"finish": "one"}, {"call": "fs_write", "args": {"path": "summary.txt", "content": "x"}},
             {"finish": "two"}]
    conn, cfg, ctx, clients = setup(tmp_path, local, [{"say": PLAN}])
    root = tasks.create(conn, "private plan", tags=["team"], pin_local=True)
    assert asyncio.run(run_team(ctx, root)) == "done"
    assert clients["claude"].calls == []
    assert all(k["pin_local"] for k in conn.execute("SELECT pin_local FROM tasks WHERE parent_id=?", (root,)))


def test_invalid_plans_fail_cleanly(tmp_path):
    conn, cfg, ctx, clients = setup(tmp_path, [{"say": "step one: do it"}], [{"say": "{\"steps\": []}"}])
    root = tasks.create(conn, "bad plans", tags=["team"])
    assert asyncio.run(run_team(ctx, root)) == "failed"
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE role='planner' AND fail_signal='schema_invalid'").fetchone()[0] == 3


def test_board_columns(tmp_path):
    conn = db.connect(tmp_path / "b.db", embed_dim=4)
    a = tasks.create(conn, "a")
    tasks.set_status(conn, tasks.create(conn, "b"), "done")
    cols = board(conn)
    assert [t["id"] for t in cols["queued"]] == [a] and len(cols["done"]) == 1
