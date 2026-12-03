"""Providers, managed llama.cpp, Claude sign-in and external harnesses (no network, no GPU needed)."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest

from evals.harness import make_cfg, make_ctx
from tandem import approvals, db, tasks
from tandem.agent import harness
from tandem.config import Config, HarnessCfg
from tandem.system import claude_auth, llamacpp, providers


def test_provider_fingerprints_tell_shared_ports_apart(monkeypatch):
    """Port 8080: llama.cpp answers /props, LocalAI answers /readyz."""
    def server(paths):
        def handler(req):
            if req.url.path in paths:
                return httpx.Response(200, json={"data": [{"id": "m1"}]} if req.url.path == "/v1/models" else {})
            return httpx.Response(404)
        return handler
    real = httpx.AsyncClient
    for fp, expect in (("/props", "llamacpp"), ("/readyz", "localai")):
        def factory(fp=fp, **kw):
            port_handlers = {8080: server({"/v1/models", fp})}

            def route(req):
                h = port_handlers.get(req.url.port)
                if h is None:
                    raise httpx.ConnectError("refused", request=req)
                return h(req)
            return real(transport=httpx.MockTransport(route))
        monkeypatch.setattr(providers.httpx, "AsyncClient", factory)
        found = [p["name"] for p in asyncio.run(providers.detect()) if p["running"]]
        assert found == [expect]


def test_build_choice(monkeypatch):
    monkeypatch.setattr(llamacpp.platform, "system", lambda: "Linux")
    monkeypatch.setattr(llamacpp.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(llamacpp, "_nvidia_driver_major", lambda: 615)
    b = llamacpp.pick_build({"gpus": [{"vendor": "nvidia"}]})
    assert b["variant"] == "ubuntu-cuda-13.5-x64" and any(a.startswith("cudart-") for a in b["assets"])
    monkeypatch.setattr(llamacpp, "_nvidia_driver_major", lambda: 550)
    assert llamacpp.pick_build({"gpus": [{"vendor": "nvidia"}]})["variant"] == "ubuntu-cuda-12.8-x64"
    assert llamacpp.pick_build({"gpus": [{"vendor": "amd"}]})["variant"] == "ubuntu-vulkan-x64"
    monkeypatch.setattr(llamacpp.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(llamacpp.platform, "machine", lambda: "arm64")
    assert llamacpp.pick_build({"gpus": []})["variant"] == "macos-arm64"


def test_server_env_uses_host_library_path_when_frozen(monkeypatch):
    monkeypatch.setattr(llamacpp.procs, "WINDOWS", False)
    monkeypatch.setattr(llamacpp, "lib_dirs", lambda binary: ["/opt/llama"])
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/app/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib64:/lib64")

    env = llamacpp._env(Path("/opt/llama-server"))

    assert env["LD_LIBRARY_PATH"].split(":") == ["/opt/llama", "/usr/lib64", "/lib64"]


def test_server_args_leave_fitting_to_llama_cpp():
    a = llamacpp.server_args(Path("/b/llama-server"), Path("/m.gguf"), 8080, "m", ctx=32768)
    assert "--jinja" in a and "-ngl" not in a and "--cpu-moe" not in a and "127.0.0.1" in a
    e = llamacpp.server_args(Path("/b/llama-server"), Path("/e.gguf"), 8081, "e", ctx=2048, embedding=True)
    assert "--embedding" in e and "--jinja" not in e


def test_qwen_1m_context_uses_yarn_and_quantized_kv_cache():
    args = llamacpp.server_args(Path("/b/llama-server"), Path("/m.gguf"), 8080,
                                "qwen3.6-35b-a3b", ctx=1_010_000)
    assert args[args.index("--rope-scaling") + 1] == "yarn"
    assert args[args.index("--rope-scale") + 1] == "3.8528442"
    assert args[args.index("--yarn-orig-ctx") + 1] == "262144"
    assert args[args.index("--cache-type-k") + 1] == "q8_0"
    assert args[args.index("--cache-type-v") + 1] == "q8_0"
    with pytest.raises(ValueError, match="only configured for qwen3.6"):
        llamacpp.server_args(Path("/b/llama-server"), Path("/m.gguf"), 8080, "other-model", ctx=1_010_000)


def test_managed_model_defaults_to_qwen_1m_context():
    assert Config().local.ctx == 1_010_000


def test_local_model_context_overflow_has_actionable_error():
    from tandem.models.local import _context_limit_error

    cfg = Config().local
    cfg.managed = True
    cfg.model = "qwen3.6-35b-a3b"
    error = _context_limit_error(
        Exception("request (47296 tokens) exceeds the available context size (32768)"), cfg)
    assert error is not None
    assert "1,010,000 tokens" in str(error)
    assert "Settings → Models" in str(error)
    assert "already configured for Qwen3.6 1M YaRN" in str(error)
    assert _context_limit_error(Exception("invalid request body"), cfg) is None


def test_local_client_translates_context_overflow(monkeypatch):
    import openai
    from tandem.models.local import ContextLimitExceeded, LocalClient

    cfg = Config().local
    cfg.managed = True
    cfg.model = "qwen3.6-35b-a3b"
    client = LocalClient(cfg)
    request = httpx.Request("POST", "http://127.0.0.1/v1/chat/completions")
    error = openai.BadRequestError(
        "request (47296 tokens) exceeds the available context size (32768)",
        response=httpx.Response(400, request=request), body={"error": "context length exceeded"})

    async def reject(**kwargs):
        raise error

    monkeypatch.setattr(client.client.chat.completions, "create", reject)
    with pytest.raises(ContextLimitExceeded, match="Settings → Models"):
        asyncio.run(client.complete("qwen3.6-35b-a3b", [{"role": "user", "content": "task"}]))


def test_download_resumes_and_verifies(tmp_path, monkeypatch):
    import hashlib
    blob = os.urandom(300_000)
    digest = hashlib.sha256(blob).hexdigest()

    def handler(req):
        rng = req.headers.get("range")
        start = int(rng.split("=")[1].split("-")[0]) if rng else 0
        return httpx.Response(206 if rng else 200, content=blob[start:])
    real = httpx.stream

    def fake_stream(method, url, **kw):
        kw.pop("follow_redirects", None)
        return httpx.Client(transport=httpx.MockTransport(handler)).stream(method, url, **{k: v for k, v in kw.items() if k == "headers"})
    monkeypatch.setattr(llamacpp.httpx, "stream", fake_stream)
    dest = tmp_path / "m.gguf"
    (tmp_path / "m.gguf.part").write_bytes(blob[:100_000])  # interrupted earlier
    llamacpp.download("https://x/m.gguf", dest, sha256=digest, expected=len(blob))
    assert dest.read_bytes() == blob
    bad = tmp_path / "bad.gguf"
    with pytest.raises(RuntimeError, match="checksum"):
        llamacpp.download("https://x/m.gguf", bad, sha256="0" * 64, expected=len(blob))
    assert not bad.exists() and not (tmp_path / "bad.gguf.part").exists()


def test_claude_signin_methods(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "anth"))
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path / "gcloud"))
    cfg = Config()
    cfg.claude.auth = "account"
    assert "not signed in" in claude_auth.unavailable(cfg)
    (tmp_path / "anth" / "credentials").mkdir(parents=True)
    (tmp_path / "anth" / "credentials" / "default.json").write_text("{}")
    assert claude_auth.unavailable(cfg) is None
    cfg.claude.auth = "google_cloud"
    assert "project" in claude_auth.unavailable(cfg)
    cfg.claude.gcp_project, cfg.claude.gcp_workspace_id = "p", "wrkspc_1"
    assert "Google" in claude_auth.unavailable(cfg)
    (tmp_path / "gcloud").mkdir()
    (tmp_path / "gcloud" / "application_default_credentials.json").write_text("{}")
    assert claude_auth.unavailable(cfg) is None
    from tandem.models.claude import make_client
    assert type(make_client(cfg.claude)).__name__ == "AsyncAnthropicGoogleCloud"
    cfg.claude.auth = "vertex"
    assert type(make_client(cfg.claude)).__name__ == "AsyncAnthropicVertex"


def test_pi_output_parsing():
    lines = [{"type": "session"}, {"type": "tool_execution_start", "toolName": "write", "args": {"path": "a"}},
             {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}}]
    final, calls, log = harness.parse_output("pi", "\n".join(json.dumps(l) for l in lines) + "\nnot json")
    assert final == "Done." and calls == 1 and log[0]["tool"] == "write"


def test_pi_isolated_command_confines_mounts(tmp_path, monkeypatch):
    from tandem import sandbox
    cfg = Config(harness=HarnessCfg(local="pi"))
    monkeypatch.setattr(harness, "available", lambda c: {"pi": {"image": True}})
    sb = sandbox.create("h1", None)
    argv, env, tmp = harness.command(cfg, sb, "m", "do it", "tandem-pi-x")
    assert argv[:3] == ["podman", "run", "--rm"]
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert mounts == [f"{sb.top}:/work:Z", f"{tmp}:/pi:Z"]  # nothing else from the host
    assert "--tools" in argv and "bash" not in argv[argv.index("--tools") + 1]
    assert "--no-context-files" in argv  # repo files are untrusted, never instructions


def test_host_harness_needs_approval_and_falls_back_when_declined(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "h.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})
    cfg.harness = HarnessCfg(local="opencode")
    cfg.limits.approval_timeout_s = 0.3
    monkeypatch.setattr(harness, "available", lambda c: {"pi": {"image": False}})
    ctx, clients = make_ctx(conn, cfg, local=[{"finish": "done by builtin"}])
    tid = tasks.create(conn, "do something")
    assert asyncio.run(__import__("tandem.agent.loop", fromlist=["run_task"]).run_task(ctx, tid)) == "done"
    a = conn.execute("SELECT * FROM approvals").fetchone()
    assert a["tool"] == "harness_opencode" and a["status"] == "expired"  # nobody approved: it never ran
    assert len(clients["local"].calls) == 1  # Tandem's own loop took over


def test_sysfs_finds_amd_gpu_and_skips_igpu(tmp_path, monkeypatch):
    from tandem.system import detect
    for card, vram in (("card0", 536870912), ("card1", 17163091968)):
        d = tmp_path / card / "device"
        d.mkdir(parents=True)
        (d / "vendor").write_text("0x1002\n")
        (d / "mem_info_vram_total").write_text(str(vram))
        (d / "mem_info_vram_used").write_text("0")
    monkeypatch.setattr(detect, "_run", lambda *a, **k: "")
    gpus = detect._sysfs_gpus(tmp_path)
    assert [(g["vendor"], g["vram_gb"]) for g in gpus] == [("amd", 16.0)]
