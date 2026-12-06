import json

import pytest
from fastapi.testclient import TestClient

from tandem import config
from tandem.web.app import create_app, token


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn))


def test_mutations_need_token(client):
    assert client.post("/api/onboarding/detect?part=hardware").status_code == 401
    r = client.post("/api/onboarding/detect?part=hardware", headers={"X-Tandem-Token": token()})
    assert r.status_code == 200 and "cpu" in r.json()


def test_bad_host_rejected(client):
    assert client.get("/onboarding", headers={"host": "evil.example:7777"}).status_code == 403


def test_page_has_token_and_no_placeholder(client):
    html = client.get("/onboarding", headers={"X-Tandem-Token": token()}).text
    assert token() in html and "{{TOKEN}}" not in html


def test_reads_are_locked_to_a_one_time_link(client):
    """Anything that can reach 127.0.0.1 (a container on the host network, another account) used to be able to
    GET /app and read the token out of the page, then approve its own actions."""
    for path in ("/onboarding", "/app", "/api/status", "/api/chat"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 401 and token() not in r.text
    link = client.post("/api/local/link", headers={"X-Tandem-Token": token()}).json()["path"]
    assert client.get("/open?code=wrong&next=/onboarding").status_code == 401
    r = client.get(link + "&next=//evil.example", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
    assert token() in client.get("/onboarding").text  # the cookie now opens pages...
    assert client.post("/api/onboarding/detect?part=hardware").status_code == 403  # ...but writes still need the header
    assert client.get(link).status_code == 401  # used once


def test_save_writes_config_and_refuses_l2(client, tmp_path):
    h = {"X-Tandem-Token": token()}
    body = {"local": {"base_url": "http://127.0.0.1:11434/v1", "model": "qwen3:8b"},
            "claude_enabled": True, "scopes": [{"path": str(tmp_path), "level": "L1"}]}
    r = client.post("/api/onboarding/preview", json=body, headers=h)
    assert r.status_code == 200 and "qwen3:8b" in r.json()["yaml"]
    assert client.post("/api/onboarding/save", json=body, headers=h).status_code == 200
    cfg = config.load()
    assert cfg.configured and cfg.claude.worker and cfg.claude.worker in cfg.claude.prices
    assert cfg.autonomy[0].level == "L1"
    bad = {**body, "scopes": [{"path": str(tmp_path), "level": "L2"}]}
    assert client.post("/api/onboarding/save", json=bad, headers=h).status_code == 400
    assert client.post("/api/onboarding/save", json={**body, "scopes": [{"path": "/", "level": "L1"}]},
                       headers=h).status_code == 400
    # saving again keeps a backup (reversible)
    client.post("/api/onboarding/save", json={**body, "claude_enabled": False}, headers=h)
    assert config.config_path().with_suffix(".yaml.bak").exists()
    assert not config.load().claude.worker


def test_recommend_by_hardware():
    from tandem.system.detect import recommend
    laptop = {"memory": {"total_gb": 32, "available_gb": 16},
              "gpus": [{"name": "GPU", "vram_gb": 8, "unified": False}], "runtimes": []}
    r = recommend(laptop)
    fits = {x["name"]: x["fit"] for x in r["chat"]}
    assert fits["qwen3.5-9b"] == "fast" and fits["qwen3.6-35b-a3b"] == "moe" and fits["qwen3.8-27b"] == "offload"
    assert r["pick"] == "qwen3.6-35b-a3b"  # best MoE: attention on GPU, experts in RAM
    big = {"memory": {"total_gb": 64, "available_gb": 40},
           "gpus": [{"name": "GPU", "vram_gb": 24, "unified": False}], "runtimes": []}
    assert recommend(big)["pick"] == "qwen3.8-27b"  # dense 27B fits fully in 24 GB
    small = {"memory": {"total_gb": 8, "available_gb": 6}, "gpus": [], "runtimes": []}
    s = recommend(small)
    assert s["budget"]["fast"] == 0 and s["pick"] == "qwen3.5-4b"
    cpu_only = {"memory": {"total_gb": 32, "available_gb": 24}, "gpus": [], "runtimes": []}
    assert recommend(cpu_only)["pick"] == "qwen3.5-9b"
    mac = {"memory": {"total_gb": 36, "available_gb": 20},
           "gpus": [{"name": "Apple M4 Pro", "vram_gb": 36, "unified": True}], "runtimes": []}
    assert recommend(mac)["pick"] == "qwen3.8-27b"


def test_flatpak_runs_host_hardware_probes(monkeypatch):
    from tandem.system import detect
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return type("Result", (), {"stdout": "/usr/bin/nvidia-smi\n", "returncode": 0})()

    monkeypatch.setenv("FLATPAK_ID", "io.github.kaorii_ako.Tandem")
    monkeypatch.setattr(detect.shutil, "which", lambda name: "/usr/bin/flatpak-spawn" if name == "flatpak-spawn" else None)
    monkeypatch.setattr(detect.subprocess, "run", fake_run)

    assert detect._run("nvidia-smi", "--query-gpu=name") == "/usr/bin/nvidia-smi\n"
    assert detect._has_command("vulkaninfo")
    assert calls == [
        ["/usr/bin/flatpak-spawn", "--host", "nvidia-smi", "--query-gpu=name"],
        ["/usr/bin/flatpak-spawn", "--host", "sh", "-c", 'command -v "$1"', "sh", "vulkaninfo"],
    ]


def test_installed_model_preferred_when_close(monkeypatch):
    from tandem.system import detect
    info = {"memory": {"total_gb": 32, "available_gb": 16},
            "gpus": [{"name": "GPU", "vram_gb": 8, "unified": False}],
            "runtimes": [{"name": "ollama", "label": "Ollama", "running": True,
                          "models": [{"name": "hf.co/ggml-org/Qwen3-Coder-30B-A3B-Instruct-GGUF:Q4_K_M", "size_gb": 18.0}]}]}
    r = detect.recommend(info)
    assert r["pick"] == "qwen3-coder-30b-a3b"  # installed, within 6 points of the best download


def test_local_client_flags_malformed_tool_calls():
    import asyncio
    import httpx
    from tandem.config import LocalCfg
    from tandem.models.local import LocalClient

    def handler(req):
        body = {"choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": "<think>hmm</think>",
            "tool_calls": [{"id": "1", "type": "function", "function": {"name": "fs_read", "arguments": "{bad"}}]}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}, "id": "x", "object": "chat.completion",
            "created": 0, "model": "m"}
        return httpx.Response(200, json=body)
    c = LocalClient(LocalCfg())
    c.client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tools = [{"name": "fs_read", "description": "", "parameters": {"type": "object"}}]
    comp = asyncio.run(c.complete("m", [{"role": "user", "content": "x"}], tools))
    assert comp.malformed and comp.text == ""


def test_anthropic_conversion_round_trips_raw_blocks_and_merges_results():
    from tandem.models.claude import to_anthropic
    raw = [{"type": "thinking", "thinking": "", "signature": "sig"},
           {"type": "tool_use", "id": "t1", "name": "fs_read", "input": {"path": "a"}},
           {"type": "tool_use", "id": "t2", "name": "fs_read", "input": {"path": "b"}}]
    system, msgs = to_anthropic([
        {"role": "system", "content": "S"}, {"role": "user", "content": "U"},
        {"role": "assistant", "content": "", "tool_calls": [], "raw": raw},
        {"role": "tool", "tool_call_id": "t1", "content": "A"},
        {"role": "tool", "tool_call_id": "t2", "content": "B"}])
    assert system == "S"
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"] == raw  # thinking blocks passed back unchanged
    assert [b["tool_use_id"] for b in msgs[2]["content"]] == ["t1", "t2"]  # one user message, all results


def test_local_model_errors_say_what_to_do():
    import httpx
    import openai

    from tandem.models.local import _status_problem

    def err(code, msg):
        r = httpx.Response(code, request=httpx.Request("POST", "http://127.0.0.1:8080/v1/chat/completions"))
        return openai.APIStatusError(msg, response=r, body=None)
    assert "context window" in _status_problem(err(400, "request (40000 tokens) exceeds the available context size"))
    assert "GPU memory" in _status_problem(err(500, '{"error":{"code":500,"message":"ggml_vulkan: OOM"}}'))
    assert "HTTP 422" in _status_problem(err(422, "bad"))
