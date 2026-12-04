import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from tandem import killswitch
from tandem import config
from tandem import db, tasks
from tandem.models.claude_code import status, available, run_in_podman
from tandem.models.gateway import ClaudeNotAllowed, Gateway, Unavailable
from tandem.sandbox import Sandbox

# The fake podman is a POSIX shebang script, so these offline tests run on Linux/macOS.
# Windows coverage for this backend is limited to the platform-independent code paths
# exercised by the rest of the suite.
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake podman executable uses a POSIX shebang")


FAKE_PODMAN = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time

mode = os.environ.get("FAKE_PODMAN_MODE", "success")

# Support podman info --format json for the availability check
if len(sys.argv) >= 3 and sys.argv[1] == "info" and sys.argv[2] == "--format" and sys.argv[3] == "json":
    print(json.dumps({"host": {"arch": "amd64", "os": "linux"}}))
    sys.exit(0)

if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.environ["FAKE_CHILD_PID"], "w").write(str(child.pid))
    time.sleep(60)
elif mode == "nonzero":
    print("must not be logged", file=sys.stderr)
    sys.exit(17)
elif mode == "malformed":
    print("{not json")
    sys.exit(0)
elif mode == "error_result":
    # The script runs inside the container, stdout goes to podman's stdout
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Credit balance is too low"}))
    sys.exit(1)
elif mode == "tool_call":
    counter = os.environ["FAKE_CALL_COUNT"]
    count = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(count + 1))
    payload = ({"text": "", "tool_calls": [{"name": "fs_write", "args": {
        "path": "result.txt", "content": "written through Tandem"}}]}
        if count == 0 else {"text": "finished with an audited file operation", "tool_calls": []})
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "result": json.dumps(payload)}))
else:
    # Read the prompt from stdin (piped by Tandem)
    prompt_json = sys.stdin.read()
    with open(os.environ["FAKE_ENV_REPORT"], "w") as f:
        json.dump({
            "argv": sys.argv[1:],
            "stdin": prompt_json[:2000],
            "api_key": "ANTHROPIC_API_KEY" in os.environ,
            "oauth": "CLAUDE_CODE_OAUTH_TOKEN" in os.environ,
            "custom_key": "CUSTOM_ANTHROPIC_KEY" in os.environ,
            "max_retries": os.environ.get("CLAUDE_CODE_MAX_RETRIES"),
        }, f)
    print(json.dumps({
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": json.dumps({"text": "finished", "tool_calls": []}),
    }))
'''


FAKE_PODMAN_FAIL_INSTALL = r'''#!/usr/bin/env python3
import sys
print("failed to install claude-code", file=sys.stderr)
sys.exit(1)
'''


@pytest.fixture
def fake_podman(tmp_path, monkeypatch):
    # Create fake podman
    podman_exe = tmp_path / "podman"
    podman_exe.write_text(FAKE_PODMAN)
    podman_exe.chmod(0o755)
    
    # Create fake claude CLI (just needs to exist on PATH for executable() check)
    claude_exe = tmp_path / "claude"
    claude_exe.write_text("#!/usr/bin/env python3\nprint('{}')\n")
    claude_exe.chmod(0o755)
    
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("FAKE_ENV_REPORT", str(tmp_path / "environment.json"))
    monkeypatch.delenv("FAKE_PODMAN_MODE", raising=False)
    monkeypatch.delenv("FAKE_CHILD_PID", raising=False)
    monkeypatch.delenv("FAKE_CALL_COUNT", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("CUSTOM_ANTHROPIC_KEY", raising=False)
    # Create a fake ~/.claude directory
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir()
    (claude_dir / ".credentials.json").write_text("{}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)
    return podman_exe


@pytest.fixture
def fake_sandbox(tmp_path):
    """Create a minimal sandbox for testing."""
    sb_dir = tmp_path / "sandbox"
    sb_dir.mkdir()
    (sb_dir / ".git").mkdir()
    # Create a minimal sandbox reference
    import json
    from dataclasses import asdict
    from tandem.sandbox import Sandbox
    sb = Sandbox("copy", str(sb_dir), "", str(sb_dir), "abc123")
    return sb


def test_cli_backend_does_not_import_the_anthropic_sdk():
    import subprocess

    root = Path(__file__).resolve().parents[1]
    code = ("import sys; sys.path.insert(0, 'src'); import tandem.models.claude_code; "
            "sys.exit(1 if 'anthropic' in sys.modules else 0)")
    subprocess.run([sys.executable, "-c", code], cwd=root, check=True)


def test_cli_backend_defaults_to_api():
    assert config.Config().claude.backend == "api"
    assert config.Config().claude.max_daily_runs > 0
    assert config.Config().claude.max_runs_per_task == 1
    with pytest.raises(ValueError):
        config.Config(claude={"max_daily_runs": 0})


def test_secret_loader_can_skip_the_configured_api_key(tmp_path, monkeypatch):
    from tandem import vault

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    vault.set_secret("CUSTOM_ANTHROPIC_KEY", "not-for-cli")
    monkeypatch.delenv("CUSTOM_ANTHROPIC_KEY")
    monkeypatch.setattr(vault, "unseal", lambda _: pytest.fail("excluded API key was decrypted"))

    assert vault.load_into_env(exclude={"CUSTOM_ANTHROPIC_KEY"}) == []
    assert "CUSTOM_ANTHROPIC_KEY" not in os.environ


def test_status_reports_podman_and_credentials(fake_podman, monkeypatch):
    cfg = config.ClaudeCfg(backend="claude_code")
    report = status(cfg)
    assert report["backend"] == "claude_code"
    assert report["podman"] is True
    assert report["credentials"] is True
    assert report["ready"] is True


def test_available_reports_missing_podman(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # no podman
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir()
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)
    cfg = config.ClaudeCfg(backend="claude_code")
    avail = available(cfg)
    assert avail["podman"] is False
    assert avail["ready"] is False


def test_available_reports_missing_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: None)
    cfg = config.ClaudeCfg(backend="claude_code")
    avail = available(cfg)
    assert avail["credentials"] is False
    assert avail["ready"] is False


def test_run_in_podman_runs_json_without_tools_and_no_credentials(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-inherit")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "do-not-inherit-either")
    cfg = config.ClaudeCfg(backend="claude_code", api_key_env="CUSTOM_ANTHROPIC_KEY")
    monkeypatch.setenv("CUSTOM_ANTHROPIC_KEY", "configured-secret")

    # The gateway filters tools to only TANDEM_TOOLS before calling run_in_podman
    allowed = [{"name": "fs_read", "description": "read", "parameters": {"type": "object"}}]
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    result = asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    assert result.text == "finished"
    report = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())
    assert report["api_key"] is False and report["oauth"] is False and report["custom_key"] is False
    # Check the prompt was passed via stdin
    assert "fs_read" in report["stdin"]


def test_run_in_podman_disables_cli_retry_loop(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.delenv("CLAUDE_CODE_MAX_RETRIES", raising=False)
    cfg = config.ClaudeCfg(backend="claude_code")

    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    report = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())
    assert report["max_retries"] == "0"


def test_run_in_podman_nonzero_exit_is_refused(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("FAKE_PODMAN_MODE", "nonzero")
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    with pytest.raises(Unavailable) as exc:
        asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    assert "17" in str(exc.value)
    assert "must not be logged" not in str(exc.value)


def test_run_in_podman_reports_cli_error_as_data(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("FAKE_PODMAN_MODE", "error_result")
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    with pytest.raises(Unavailable) as exc:
        asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    assert "exited with status 1" in str(exc.value)
    assert "Credit balance is too low" in str(exc.value)
    assert "\n" not in str(exc.value)


def test_run_in_podman_malformed_json_is_returned_as_malformed(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("FAKE_PODMAN_MODE", "malformed")
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    result = asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    assert result.malformed
    assert "not json" not in result.text


def test_run_in_podman_timeout_kills_process_tree(fake_podman, fake_sandbox, tmp_path, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("FAKE_PODMAN_MODE", "hang")
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_CHILD_PID", str(pid_file))
    cfg = config.ClaudeCfg(backend="claude_code", timeout_s=0.2)
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    with pytest.raises(Unavailable, match="timed out"):
        asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 0.2))

    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except OSError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("Claude Code descendant survived timeout cleanup")


def test_kill_switch_cancels_podman_and_kills_process_tree(fake_podman, fake_sandbox, tmp_path, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_PODMAN_MODE", "hang")
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_CHILD_PID", str(pid_file))
    cfg = config.ClaudeCfg(backend="claude_code", timeout_s=30)
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    async def run():
        pending = asyncio.create_task(killswitch.guard(
            run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0), poll_s=0.01))
        deadline = time.monotonic() + 3
        while not pid_file.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert pid_file.exists()
        killswitch.engage("test")
        try:
            with pytest.raises(killswitch.Killed):
                await pending
        finally:
            killswitch.release()

    asyncio.run(run())
    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except OSError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("Claude Code descendant survived the kill switch")


def test_run_in_podman_missing_podman_is_refused(tmp_path, monkeypatch, fake_sandbox):
    from tandem.models.claude_code import _prompt
    monkeypatch.setenv("PATH", str(tmp_path))  # no podman
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir()
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    with pytest.raises(Unavailable, match="podman is required"):
        asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))


def test_run_in_podman_missing_credentials_is_refused(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: None)
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    with pytest.raises(Unavailable, match="credentials not found"):
        asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))


def test_run_in_podman_does_not_decrypt_secrets_from_tandems_vault(fake_podman, fake_sandbox, monkeypatch):
    from tandem.models.claude_code import _prompt
    from tandem import vault

    vault.set_secret("CUSTOM_ANTHROPIC_KEY", "sealed-in-tandem")
    os.environ.pop("CUSTOM_ANTHROPIC_KEY", None)
    monkeypatch.setattr(vault, "unseal", lambda _: pytest.fail("the CLI path decrypted a Tandem vault secret"))
    cfg = config.ClaudeCfg(backend="claude_code", api_key_env="CUSTOM_ANTHROPIC_KEY")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    result = asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))
    assert result.text == "finished"


def test_cli_runtime_failure_is_audited_as_a_failure_not_a_refusal(fake_podman, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_PODMAN_MODE", "nonzero")
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir(exist_ok=True)
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)
    task_id = tasks.create(conn, "fails in the CLI", tags=["claude_ok"], actor="human:test")

    # Need to create a run with sandbox_ref first
    from tandem.agent.loop import start_run
    from tandem.router import Route
    from tandem.sandbox import Sandbox
    sb = Sandbox("copy", str(tmp_path / "sandbox_" / task_id), "", str(tmp_path / "sandbox_" / task_id), "abc123")
    (tmp_path / "sandbox_" / task_id).mkdir(parents=True, exist_ok=True)

    ctx = type('obj', (object,), {'conn': conn})()
    run_id = start_run(ctx, tasks.get(conn, task_id), Route("run", 3, "claude_code", "Claude Code (subscription CLI)", "test"), role="worker")
    # Update run with sandbox_ref
    conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb.ref(), run_id))

    with pytest.raises(Unavailable, match="17"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                     task=tasks.get(conn, task_id), run_id=run_id))

    events = [r[0] for r in conn.execute("SELECT event FROM audit_log ORDER BY id")]
    assert "claude_code_failed" in events and "claude_refused" not in events


def test_status_only_looks_up_executable_on_path(fake_podman, monkeypatch):
    cfg = config.ClaudeCfg(backend="claude_code")

    report = status(cfg)

    assert report == {"backend": "claude_code", "executable": shutil.which("claude"),
                      "podman": True, "credentials": True, "ready": True}


def test_cli_backend_requires_human_approval_even_when_ask_first_is_off(tmp_path):
    conn = db.connect(tmp_path / "tandem.db")
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.claude.ask_first = False
    gateway = Gateway(cfg, conn)
    tid = tasks.create(conn, "needs CLI")

    assert "waiting for your OK" in gateway.claude_unavailable(task=tasks.get(conn, tid))
    with pytest.raises(ClaudeNotAllowed):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                     task=tasks.get(conn, tid), run_id="run"))
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='claude_refused'").fetchone()[0] == 1


def test_cli_backend_is_disabled_in_public_mode_and_for_non_admin_tasks(tmp_path):
    conn = db.connect(tmp_path / "tandem.db")
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.public.enabled = True
    gateway = Gateway(cfg, conn)
    task = {"id": "public-task", "tags": ["claude_ok"], "owner_admin": True}
    assert "disabled in public mode" in gateway.claude_unavailable(task=task)
    cfg.public.enabled = False
    task["owner_admin"] = False
    assert "admin-only" in gateway.claude_unavailable(task=task)


def test_cli_backend_never_auto_escalates_automated_tasks(fake_podman, tmp_path):
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)

    for source in ("schedule", "watch", "cron", "file_event", "agent", "proactive", "webhook", "proposal"):
        task = {"id": source, "source": source, "tags": [], "owner_admin": True}
        assert "waiting for your OK" in gateway.claude_unavailable(task=task)
        task["tags"] = ["claude_ok"]  # only a human can add this tag, so this is explicit approval
        assert gateway.claude_unavailable(task=task) is None


def test_cli_backend_daily_and_per_task_run_caps(fake_podman, tmp_path):
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.claude.max_daily_runs = 1
    cfg.claude.max_runs_per_task = 1
    cfg.autonomy = []
    gateway = Gateway(cfg, conn)

    # We need a sandbox for the run to work
    from tandem.sandbox import Sandbox
    sb = Sandbox("copy", str(tmp_path / "sandbox_1"), "", str(tmp_path / "sandbox_1"), "abc123")
    (tmp_path / "sandbox_1").mkdir(parents=True, exist_ok=True)

    task_id = tasks.create(conn, "run once", tags=["claude_ok"], actor="human:test")
    task = tasks.get(conn, task_id)

    from tandem.agent.loop import start_run
    from tandem.router import Route
    ctx = type('obj', (object,), {'conn': conn})()
    run_id = start_run(ctx, task, Route("run", 3, "claude_code", "Claude Code (subscription CLI)", "test"), role="worker")
    conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb.ref(), run_id))

    first = asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [], task=task,
                                          run_id=run_id))
    assert first.text == "finished"

    # Second run on same task - should hit per-task cap
    run_id2 = start_run(ctx, task, Route("run", 3, "claude_code", "Claude Code (subscription CLI)", "test"), role="worker")
    conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb.ref(), run_id2))
    with pytest.raises(ClaudeNotAllowed, match="per-task run cap"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [], task=task,
                                     run_id=run_id2))

    # Another task - should hit daily cap
    other_id = tasks.create(conn, "another task", tags=["claude_ok"], actor="human:test")
    run_id3 = start_run(ctx, tasks.get(conn, other_id), Route("run", 3, "claude_code", "Claude Code (subscription CLI)", "test"), role="worker")
    sb2 = Sandbox("copy", str(tmp_path / "sandbox_2"), "", str(tmp_path / "sandbox_2"), "abc123")
    (tmp_path / "sandbox_2").mkdir(parents=True, exist_ok=True)
    conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb2.ref(), run_id3))
    with pytest.raises(ClaudeNotAllowed, match="daily run cap"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                     task=tasks.get(conn, other_id), run_id=run_id3))


def test_cli_model_tool_proposal_uses_tandems_approved_tool_and_diff_flow(
        fake_podman, tmp_path, monkeypatch):
    from tandem.agent.loop import Ctx, run_task
    from tandem.sandbox import Sandbox

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_PODMAN_MODE", "tool_call")
    monkeypatch.setenv("FAKE_CALL_COUNT", str(tmp_path / "calls"))
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir(exist_ok=True)
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)

    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.claude.max_daily_runs = 5

    # Need a sandbox that the task will use
    task_id = tasks.create(conn, "write a file", tags=["claude_ok"], actor="human:test")
    ctx = Ctx(cfg, conn, Gateway(cfg, conn))

    assert asyncio.run(run_task(ctx, task_id)) == "done"
    task_run = conn.execute("SELECT provider, model, diff FROM runs WHERE task_id=?", (task_id,)).fetchone()
    assert task_run["provider"] == "claude_code"
    assert task_run["model"] == "Claude Code (subscription CLI)"
    assert "result.txt" in task_run["diff"]


def test_cli_prompt_never_includes_private_procedures(fake_podman, tmp_path):
    from tandem.agent.loop import Ctx, run_task
    from tandem.memory.store import Memory

    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    mem = Memory(conn)
    for text, private in (("PUBLIC-PROCEDURE", False), ("PRIVATE-PROCEDURE", True)):
        asyncio.run(mem.add("procedural", text, "user", "app", untrusted=False, private=private,
                            actor="human:test"))
    task_id = tasks.create(conn, "use the procedures", tags=["claude_ok"], actor="human:test")

    assert asyncio.run(run_task(Ctx(cfg, conn, Gateway(cfg, conn)), task_id)) == "done"
    prompt = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())["stdin"]
    assert "PUBLIC-PROCEDURE" in prompt
    assert "PRIVATE-PROCEDURE" not in prompt


def test_cli_backend_refuses_when_global_process_lock_is_held(fake_podman, tmp_path, monkeypatch):
    from tandem.system.procs import InstanceLock
    from tandem.config import home

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    claude_dir = tmp_path / "fake_claude_dir"
    claude_dir.mkdir(exist_ok=True)
    monkeypatch.setattr("tandem.models.claude_code._claude_credential_dir", lambda: claude_dir)
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)
    task_id = tasks.create(conn, "serialized", tags=["claude_ok"], actor="human:test")

    from tandem.sandbox import Sandbox
    from tandem.agent.loop import start_run
    from tandem.router import Route
    sb = Sandbox("copy", str(tmp_path / "sandbox_lock"), "", str(tmp_path / "sandbox_lock"), "abc123")
    (tmp_path / "sandbox_lock").mkdir(parents=True, exist_ok=True)

    ctx = type('obj', (object,), {'conn': conn})()
    run_id = start_run(ctx, tasks.get(conn, task_id), Route("run", 3, "claude_code", "Claude Code (subscription CLI)", "test"), role="worker")
    conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb.ref(), run_id))

    lock = InstanceLock(home() / "claude-code.lock")
    assert lock.acquire()
    try:
        with pytest.raises(ClaudeNotAllowed, match="already running"):
            asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                         task=tasks.get(conn, task_id), run_id=run_id))
    finally:
        lock.release()


def test_cli_status_is_path_only_and_verify_requires_explicit_confirmation(
        fake_podman, tmp_path, monkeypatch, capsys):
    from tandem import cli
    from tandem.system import claude_auth

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    config.save(cfg)
    monkeypatch.setattr(claude_auth, "status", lambda _: pytest.fail("API auth status inspected credentials"))

    assert cli.main(["claude", "status"]) == 0
    output = capsys.readouterr().out
    assert "claude_code" in output and "executable" in output

    assert cli.main(["claude", "verify"]) != 0
    assert "confirm-real-request" in capsys.readouterr().out
    assert not (tmp_path / "tandem.db").exists()

    assert cli.main(["claude", "verify", "--confirm-real-request"]) == 0
    conn = db.connect(tmp_path / "tandem.db")
    assert conn.execute("SELECT COUNT(*) FROM claude_code_runs").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='model_call'").fetchone()[0] == 1


def test_podman_confinement_mounts_sandbox_rw_and_credentials_ro(fake_podman, fake_sandbox, monkeypatch):
    """Verify the podman argv includes the correct mount flags."""
    from tandem.models.claude_code import _prompt, run_in_podman
    import asyncio

    # We'll capture the argv passed to create_subprocess_exec by patching it
    captured_argv = {}
    original_create_subprocess_exec = asyncio.create_subprocess_exec

    async def capture_argv(*argv, **kwargs):
        captured_argv["argv"] = argv
        # Return a mock process that succeeds
        class MockProc:
            async def communicate(self, input=None):
                return (b'{"type":"result","subtype":"success","is_error":false,"result":"{\\"text\\":\\"finished\\",\\"tool_calls\\":[]}"}', b"")
            async def wait(self):
                return 0
            @property
            def pid(self):
                return 12345
            @property
            def returncode(self):
                return 0
        return MockProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture_argv)

    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    argv = captured_argv.get("argv", ())
    # Check sandbox is mounted at /work (argv[0] is podman, argv[1] is run, etc.)
    # Find the -v arguments
    v_args = [argv[i+1] for i, a in enumerate(argv) if a == "-v" and i+1 < len(argv)]
    # Check sandbox is mounted at /work with :Z
    assert any("/work:Z" in a for a in v_args), f"No /work:Z mount in {v_args}"
    # Check credentials mounted read-only with :ro,Z
    assert any(":ro,Z" in a and ".claude" in a for a in v_args), f"No ro credentials mount in {v_args}"
    # Check security options
    assert "--security-opt" in argv and "no-new-privileges" in argv
    assert "--cap-drop" in argv and "ALL" in argv
    # Check network=host for API access
    assert "--network=host" in argv
    # Check user namespace (non-root on Linux)
    if os.name != "nt":
        assert "--user" in argv


def test_podman_confinement_no_host_fs_access(fake_podman, fake_sandbox, monkeypatch):
    """The container should only see /work (sandbox) and ~/.claude (read-only)."""
    from tandem.models.claude_code import _prompt
    cfg = config.ClaudeCfg(backend="claude_code")
    allowed = []
    prompt = _prompt([{"role": "user", "content": "do the task"}], allowed)

    asyncio.run(run_in_podman(cfg, fake_sandbox, prompt, allowed, 30.0))

    report = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())
    argv = report["argv"]
    # Only two -v mounts expected
    v_mounts = [a for a in argv if a.startswith("-v") or (argv[argv.index(a)-1] == "-v" if a != argv[0] else False)]
    # Actually let's check the -v pairs properly
    mounts = []
    i = 0
    while i < len(argv):
        if argv[i] == "-v" and i + 1 < len(argv):
            mounts.append(argv[i + 1])
        i += 1
    # Should have exactly 2 mounts: sandbox and credentials
    assert len(mounts) == 2
    work_mount = [m for m in mounts if "/work:Z" in m]
    creds_mount = [m for m in mounts if ":ro,Z" in m and ".claude" in m]
    assert len(work_mount) == 1
    assert len(creds_mount) == 1