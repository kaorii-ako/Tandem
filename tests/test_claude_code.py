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
from tandem.models.claude_code import ClaudeCodeClient, status
from tandem.models.gateway import ClaudeNotAllowed, Gateway, Unavailable

# The fake CLI is a POSIX shebang script, so these offline tests run on Linux/macOS. Windows coverage for this
# backend is limited to the platform-independent code paths exercised by the rest of the suite.
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake Claude Code executable uses a POSIX shebang")


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time

mode = os.environ.get("FAKE_MODE", "success")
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
    prompt = sys.argv[sys.argv.index("-p") + 1]
    with open(os.environ["FAKE_ENV_REPORT"], "w") as f:
        json.dump({
            "argv": sys.argv[1:],
            "api_key": "ANTHROPIC_API_KEY" in os.environ,
            "oauth": "CLAUDE_CODE_OAUTH_TOKEN" in os.environ,
            "custom_key": "CUSTOM_ANTHROPIC_KEY" in os.environ,
            "max_retries": os.environ.get("CLAUDE_CODE_MAX_RETRIES"),
            "prompt": prompt,
        }, f)
    print(json.dumps({
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": json.dumps({"text": "finished", "tool_calls": []}),
    }))
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    executable = tmp_path / "claude"
    executable.write_text(FAKE_CLAUDE)
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("FAKE_ENV_REPORT", str(tmp_path / "environment.json"))
    monkeypatch.delenv("FAKE_MODE", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("CUSTOM_ANTHROPIC_KEY", raising=False)
    return executable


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


def test_cli_runs_json_without_tools_and_does_not_inherit_credentials(fake_claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-inherit")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "do-not-inherit-either")
    cfg = config.ClaudeCfg(backend="claude_code", api_key_env="CUSTOM_ANTHROPIC_KEY")
    monkeypatch.setenv("CUSTOM_ANTHROPIC_KEY", "configured-secret")
    client = ClaudeCodeClient(cfg)

    result = asyncio.run(client.complete("Claude Code (subscription CLI)", [
        {"role": "user", "content": "do the task"},
    ], [{"name": "fs_read", "description": "read", "parameters": {"type": "object"}},
        {"name": "shell", "description": "run shell", "parameters": {"type": "object"}},
        {"name": "web_fetch", "description": "network", "parameters": {"type": "object"}}]))

    report = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())
    assert result.text == "finished"
    assert report["api_key"] is False and report["oauth"] is False and report["custom_key"] is False
    assert report["argv"][0] == "-p"
    assert report["argv"][report["argv"].index("--output-format") + 1] == "json"
    assert "--no-session-persistence" in report["argv"]
    assert "--disable-slash-commands" in report["argv"]
    assert report["argv"][report["argv"].index("--tools") + 1] == ""
    assert "--safe-mode" in report["argv"]
    assert "--strict-mcp-config" in report["argv"]
    assert report["argv"][report["argv"].index("--disallowedTools") + 1] == "mcp__*"
    assert "fs_read" in report["prompt"]
    assert "shell" not in report["prompt"] and "web_fetch" not in report["prompt"]


def test_cli_disables_the_cli_own_retry_loop(fake_claude, monkeypatch):
    # The CLI retries failed API requests internally (10 attempts by default, with backoff). Those retries
    # would spend Tandem's whole timeout and then be reported as a timeout, hiding the real cause
    # (signed out, no credit, overloaded). Tandem does not retry CLI calls, so the child must not either.
    monkeypatch.delenv("CLAUDE_CODE_MAX_RETRIES", raising=False)
    cfg = config.ClaudeCfg(backend="claude_code")

    asyncio.run(ClaudeCodeClient(cfg).complete("Claude Code (subscription CLI)", [
        {"role": "user", "content": "do the task"},
    ], []))

    report = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())
    assert report["max_retries"] == "0"


def test_cli_nonzero_exit_is_refused_without_logging_child_output(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "nonzero")
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code"))

    with pytest.raises(Unavailable) as exc:
        asyncio.run(client.complete("Claude Code (subscription CLI)", [], []))

    assert "17" in str(exc.value)
    assert "must not be logged" not in str(exc.value)


def test_cli_nonzero_exit_reports_the_cli_own_error_as_data(fake_claude, monkeypatch):
    # A real CLI failure (signed out, no credit, overloaded) is one line of JSON on stdout; without it every
    # failure reads "exited with status 1" and the person has no idea what actually went wrong.
    monkeypatch.setenv("FAKE_MODE", "error_result")
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code"))

    with pytest.raises(Unavailable) as exc:
        asyncio.run(client.complete("Claude Code (subscription CLI)", [], []))

    assert "exited with status 1" in str(exc.value)
    assert "Credit balance is too low" in str(exc.value)
    assert "\n" not in str(exc.value)


def test_cli_malformed_json_is_returned_as_untrusted_malformed_completion(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "malformed")
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code"))

    result = asyncio.run(client.complete("Claude Code (subscription CLI)", [], []))

    assert result.malformed
    assert "not json" not in result.text


def test_cli_timeout_kills_the_process_tree(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODE", "hang")
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_CHILD_PID", str(pid_file))
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code", timeout_s=0.2))

    with pytest.raises(Unavailable, match="timed out"):
        asyncio.run(client.complete("Claude Code (subscription CLI)", [], []))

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


def test_kill_switch_cancels_cli_and_kills_its_process_tree(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_MODE", "hang")
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_CHILD_PID", str(pid_file))
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code", timeout_s=30))

    async def run():
        pending = asyncio.create_task(killswitch.guard(
            client.complete("Claude Code (subscription CLI)", [], []), poll_s=0.01))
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


def test_cli_missing_executable_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # no `claude` here
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code"))

    with pytest.raises(Unavailable, match="not on PATH"):
        asyncio.run(client.complete("Claude Code (subscription CLI)", [], []))


def test_cli_does_not_decrypt_secrets_from_tandems_vault(fake_claude, monkeypatch):
    from tandem import vault

    vault.set_secret("CUSTOM_ANTHROPIC_KEY", "sealed-in-tandem")
    os.environ.pop("CUSTOM_ANTHROPIC_KEY", None)
    monkeypatch.setattr(vault, "unseal", lambda _: pytest.fail("the CLI path decrypted a Tandem vault secret"))
    client = ClaudeCodeClient(config.ClaudeCfg(backend="claude_code", api_key_env="CUSTOM_ANTHROPIC_KEY"))

    assert asyncio.run(client.complete("Claude Code (subscription CLI)", [], [])).text == "finished"


def test_cli_runtime_failure_is_audited_as_a_failure_not_a_refusal(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "nonzero")
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)
    task_id = tasks.create(conn, "fails in the CLI", tags=["claude_ok"], actor="human:test")

    with pytest.raises(Unavailable, match="17"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                    task=tasks.get(conn, task_id), run_id="cli-failure"))

    events = [r[0] for r in conn.execute("SELECT event FROM audit_log ORDER BY id")]
    assert "claude_code_failed" in events and "claude_refused" not in events


def test_status_only_looks_up_executable_on_path(fake_claude, monkeypatch):
    cfg = config.ClaudeCfg(backend="claude_code")

    report = status(cfg)

    assert report == {"backend": "claude_code", "executable": shutil.which("claude")}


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


def test_cli_backend_never_auto_escalates_automated_tasks(fake_claude, tmp_path):
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)

    for source in ("schedule", "watch", "cron", "file_event", "agent", "proactive", "webhook", "proposal"):
        task = {"id": source, "source": source, "tags": [], "owner_admin": True}
        assert "waiting for your OK" in gateway.claude_unavailable(task=task)
        task["tags"] = ["claude_ok"]  # only a human can add this tag, so this is explicit approval
        assert gateway.claude_unavailable(task=task) is None


def test_cli_backend_daily_and_per_task_run_caps(fake_claude, tmp_path):
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.claude.max_daily_runs = 1
    cfg.claude.max_runs_per_task = 1
    cfg.autonomy = []
    gateway = Gateway(cfg, conn)
    task_id = tasks.create(conn, "run once", tags=["claude_ok"], actor="human:test")
    task = tasks.get(conn, task_id)

    first = asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [], task=task,
                                         run_id="first"))
    assert first.text == "finished"
    with pytest.raises(ClaudeNotAllowed, match="per-task run cap"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [], task=task,
                                    run_id="second"))
    other_id = tasks.create(conn, "another task", tags=["claude_ok"], actor="human:test")
    with pytest.raises(ClaudeNotAllowed, match="daily run cap"):
        asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                    task=tasks.get(conn, other_id), run_id="third"))


def test_cli_model_tool_proposal_uses_tandems_approved_tool_and_diff_flow(
        fake_claude, tmp_path, monkeypatch):
    from tandem.agent.loop import Ctx, run_task

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_MODE", "tool_call")
    monkeypatch.setenv("FAKE_CALL_COUNT", str(tmp_path / "calls"))
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    cfg.claude.max_daily_runs = 5
    task_id = tasks.create(conn, "write a file", tags=["claude_ok"], actor="human:test")
    ctx = Ctx(cfg, conn, Gateway(cfg, conn))

    assert asyncio.run(run_task(ctx, task_id)) == "done"
    task_run = conn.execute("SELECT provider, model, diff FROM runs WHERE task_id=?", (task_id,)).fetchone()
    assert task_run["provider"] == "claude_code"
    assert task_run["model"] == "Claude Code (subscription CLI)"
    assert "result.txt" in task_run["diff"]
    assert (tmp_path / "sandboxes" / task_id / "result.txt").read_text() == "written through Tandem"
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='tool_call'").fetchone()[0] == 1


def test_cli_prompt_never_includes_private_procedures(fake_claude, tmp_path):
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
    prompt = json.loads(Path(os.environ["FAKE_ENV_REPORT"]).read_text())["prompt"]
    assert "PUBLIC-PROCEDURE" in prompt
    assert "PRIVATE-PROCEDURE" not in prompt


def test_cli_backend_refuses_when_global_process_lock_is_held(fake_claude, tmp_path, monkeypatch):
    from tandem.system.procs import InstanceLock
    from tandem.config import home

    monkeypatch.setenv("TANDEM_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "tandem.db", embed_dim=4)
    cfg = config.Config()
    cfg.claude.backend = "claude_code"
    gateway = Gateway(cfg, conn)
    task_id = tasks.create(conn, "serialized", tags=["claude_ok"], actor="human:test")
    lock = InstanceLock(home() / "claude-code.lock")
    assert lock.acquire()
    try:
        with pytest.raises(ClaudeNotAllowed, match="already running"):
            asyncio.run(gateway.complete("claude_code", "Claude Code (subscription CLI)", [],
                                        task=tasks.get(conn, task_id), run_id="locked"))
    finally:
        lock.release()


def test_cli_status_is_path_only_and_verify_requires_explicit_confirmation(
        fake_claude, tmp_path, monkeypatch, capsys):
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
