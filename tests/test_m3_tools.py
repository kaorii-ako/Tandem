from conftest import exists_cmd
import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from evals.harness import make_cfg, make_ctx, run_def
from tandem import approvals, db, permissions, sandbox, tasks
from tandem.agent.loop import run_task
from tandem.config import AutonomyRule
from tandem.tools.builtin import _check_url, default_registry


def git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    (r / "a.txt").write_text("one\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    (r / "a.txt").write_text("one\nuncommitted\n")  # user's work in progress
    (r / "new.txt").write_text("untracked\n")
    return r


def test_worktree_sandbox_snapshot_diff_apply_reset(repo):
    sb = sandbox.create("t1", str(repo))
    assert sb.kind == "worktree"
    assert (sb.root / "a.txt").read_text() == "one\nuncommitted\n" and (sb.root / "new.txt").exists()
    (sb.root / "b.txt").write_text("agent\n")
    for junk in ("__pycache__/b.cpython-312.pyc", "pkg/__pycache__/c.pyc", ".pytest_cache/v/cache/nodeids"):
        (sb.root / junk).parent.mkdir(parents=True, exist_ok=True)
        (sb.root / junk).write_bytes(b"\0junk")
    d = sb.diff()
    assert "b.txt" in d and "uncommitted" not in d  # diff is only the agent's change
    assert "pycache" not in d and "pytest_cache" not in d  # nor what running its tests left behind
    assert not (repo / "b.txt").exists()  # real folder untouched until a human applies
    sandbox.apply(sb, d)
    assert (repo / "b.txt").read_text() == "agent\n"
    sb.reset()
    assert not (sb.root / "b.txt").exists()
    with pytest.raises(PermissionError):
        sb.resolve("../../etc/passwd")
    with pytest.raises(PermissionError):
        sb.resolve(".git/config")
    sb.remove()


@pytest.mark.parametrize("kind", ["worktree", "copy", "empty"])
def test_a_container_cannot_make_host_git_run_code(kind, repo, tmp_path):
    """The shell runs in podman with the sandbox folder mounted. Nothing written there (a .git with a hook or
    core.fsmonitor, or a worktree's .git file pointed at such a repo) may run when Tandem diffs or resets."""
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "x.md").write_text("hi\n")
    sb = sandbox.create(f"t-{kind}", {"worktree": str(repo), "copy": str(plain), "empty": None}[kind])
    assert sb.kind == kind and sb.git_dir and not Path(sb.git_dir).is_relative_to(sb.top)
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil"
    subprocess.run(["git", "init", "-q", str(evil)], check=True)
    for gd in (evil / ".git", Path(sb.top) / ".git"):
        if gd.is_file():
            gd.unlink()
        (gd / "hooks").mkdir(parents=True, exist_ok=True)
        hook = f"#!/bin/sh\ntouch {marker}\n"
        for name in ("pre-commit", "post-checkout", "reference-transaction"):
            (gd / "hooks" / name).write_text(hook)
            (gd / "hooks" / name).chmod(0o755)
        cfg = gd / "config"
        cfg.write_text((cfg.read_text() if cfg.exists() else "") + f"[core]\n\tfsmonitor = touch {marker}\n")
    if kind == "worktree":
        shutil.rmtree(Path(sb.top) / ".git")
        (Path(sb.top) / ".git").write_text(f"gitdir: {evil / '.git'}\n")
    (sb.root / "b.txt").write_text("agent\n")
    assert "b.txt" in sb.diff()
    sandbox._snapshot(sb.top, "next", sb.git_dir)
    sb.reset()
    assert not marker.exists()
    sb.remove()


def test_plain_folder_copy_sandbox(tmp_path):
    src = tmp_path / "plain"
    src.mkdir()
    (src / "x.md").write_text("hi\n")
    sb = sandbox.create("t2", str(src))
    assert sb.kind == "copy"
    (sb.root / "x.md").write_text("hello\n")
    sandbox.apply(sb, sb.diff())
    assert (src / "x.md").read_text() == "hello\n"


def test_permissions_matrix(tmp_path):
    cfg = make_cfg(tmp_path, {})
    (tmp_path / "a" / "b").mkdir(parents=True)
    cfg.autonomy = [AutonomyRule(path=str(tmp_path / "a"), level="L0"),
                    AutonomyRule(path=str(tmp_path / "a" / "b"), level="L1", tools=["fs_read", "fs_write", "email_send"])]
    reg = default_registry(cfg)
    t = lambda scope, **kw: {"id": "x", "scope_dir": str(scope), "max_level": "L2", "pin_local": 0, **kw}
    assert permissions.decide(cfg, t(tmp_path / "a"), reg.tools["fs_write"]).verdict == "deny"  # L0
    assert permissions.decide(cfg, t(tmp_path / "a"), reg.tools["fs_read"]).verdict == "allow"
    assert permissions.decide(cfg, t(tmp_path / "a" / "b"), reg.tools["fs_write"]).verdict == "allow"  # longest wins
    assert permissions.decide(cfg, t(tmp_path / "a" / "b"), reg.tools["grep"]).verdict == "deny"  # not in tools list
    assert permissions.decide(cfg, t(tmp_path / "a" / "b"), reg.tools["email_send"]).verdict == "approve"
    assert permissions.decide(cfg, t(tmp_path / "a" / "b", max_level="L1"), reg.tools["email_send"]).verdict == "deny"
    assert permissions.decide(cfg, t(tmp_path / "zzz"), reg.tools["fs_write"]).verdict == "deny"  # ungranted folder
    assert permissions.decide(cfg, t(tmp_path / "zzz"), reg.tools["fs_read"]).verdict == "deny"  # not even reads
    assert permissions.decide(cfg, t(tmp_path / "a", pin_local=1), reg.tools["web_fetch"]).verdict == "deny"


def test_ssrf_blocked():
    from tandem.config import Config
    for url in ["http://127.0.0.1:7777/api/x", "http://localhost:11434/api/pull", "file:///etc/passwd",
                "http://10.0.0.1/", "http://[::1]/", "http://100.100.100.100/", "http://[::ffff:127.0.0.1]/",
                "http://169.254.169.254/latest/meta-data"]:
        with pytest.raises((PermissionError, ValueError)):
            _check_url(url, Config())


def test_l1_task_writes_only_to_sandbox_and_verify_gates(repo, tmp_path):
    d = {"spec": "add hello.txt", "scope": str(repo), "verify": exists_cmd("hello.txt"),
         "autonomy": [{"path": str(repo), "level": "L1"}],
         "local": [{"call": "fs_write", "args": {"path": "hello.txt", "content": "hi"}}, {"finish": "added"}]}
    r = asyncio.run(run_def(d, tmp_path))
    assert r["status"] == "done"
    assert "hello.txt" in r["runs"][-1]["diff"] and not (repo / "hello.txt").exists()


def test_failing_verify_escalates_with_tests_failed(repo, tmp_path):
    d = {"spec": "fix it", "scope": str(repo), "verify": exists_cmd("fixed.txt"),
         "autonomy": [{"path": str(repo), "level": "L1"}],
         "local": [{"finish": "I think it's fixed"}],  # claims success; the verifier disagrees
         "claude": [{"call": "fs_write", "args": {"path": "fixed.txt", "content": "ok"}}, {"finish": "fixed"}]}
    r = asyncio.run(run_def(d, tmp_path))
    assert [x["fail_signal"] for x in r["runs"]] == ["tests_failed", "tests_failed", None]
    assert r["status"] == "done" and r["runs"][-1]["provider"] == "claude"


def test_external_action_waits_for_human(tmp_path):
    conn = db.connect(tmp_path / "x.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})
    ctx, _ = make_ctx(conn, cfg, local=[{"call": "email_send", "args": {"to": "a@b.c", "subject": "s", "body": "b"}},
                                        {"finish": "sent"}])
    cfg.limits.approval_timeout_s = 10
    tid = tasks.create(conn, "email the team")

    async def human():
        while not approvals.pending(conn):
            await asyncio.sleep(0.05)
        a = approvals.pending(conn)[0]
        assert tasks.get(conn, tid)["status"] == "waiting_approval"
        with pytest.raises(PermissionError):
            approvals.decide(conn, a["id"], True, "agent:sneaky")
        approvals.decide(conn, a["id"], True, "human:test")

    async def both():
        return await asyncio.gather(run_task(ctx, tid), human())
    status, _ = asyncio.run(both())
    assert status == "done"
    from tandem.config import home
    assert list((home() / "outbox").glob("*.eml"))


def test_rejected_action_is_not_executed(tmp_path):
    conn = db.connect(tmp_path / "x.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})
    ctx, clients = make_ctx(conn, cfg, local=[{"call": "email_send", "args": {"to": "a@b.c", "subject": "s", "body": "b"}},
                                              {"finish": "could not send"}])
    tid = tasks.create(conn, "email")

    async def human():
        while not approvals.pending(conn):
            await asyncio.sleep(0.05)
        approvals.decide(conn, approvals.pending(conn)[0]["id"], False, "human:test", "not now")

    async def both():
        return await asyncio.gather(run_task(ctx, tid), human())
    asyncio.run(both())
    from tandem.config import home
    assert not (home() / "outbox").exists()
    tool_msgs = [m for m in clients["local"].calls[1]["messages"] if m["role"] == "tool"]
    assert "rejected" in tool_msgs[0]["content"]


def test_bad_tool_args_are_schema_invalid(tmp_path):
    d = {"spec": "write", "autonomy": [], "local": [{"call": "fs_write", "args": {"path": 3}}]}
    r = asyncio.run(run_def(d, tmp_path))
    assert r["runs"][0]["fail_signal"] == "schema_invalid"
