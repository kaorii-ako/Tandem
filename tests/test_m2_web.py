import json

import pytest
from fastapi.testclient import TestClient

from tandem import config
from tandem.web.app import create_app, token


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn))


def test_mutations_need_token(client):
    assert client.post("/api/onboarding/detect?part=hardware").status_code == 403
    r = client.post("/api/onboarding/detect?part=hardware", headers={"X-Tandem-Token": token()})
    assert r.status_code == 200 and "cpu" in r.json()


def test_bad_host_rejected(client):
    assert client.get("/onboarding", headers={"host": "evil.example:7777"}).status_code == 403


def test_page_has_token_and_no_placeholder(client):
    html = client.get("/onboarding").text
    assert token() in html and "{{TOKEN}}" not in html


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


def test_recommend_prefers_installed_unless_much_smaller():
    from tandem.system.detect import recommend
    base = {"memory": {"total_gb": 32, "available_gb": 16},
            "gpus": [{"name": "GPU", "vram_gb": 8, "unified": False}]}
    small = {**base, "runtimes": [{"running": True, "models": [{"name": "llama3.2:3b", "size_gb": 2.0}]}]}
    assert recommend(small)["pick"] == "qwen3:8b"  # 2 GB installed vs 5.2 GB available: download wins
    mid = {**base, "runtimes": [{"running": True, "models": [{"name": "qwen2.5-coder:7b", "size_gb": 4.7}]}]}
    assert recommend(mid)["pick"] == "qwen2.5-coder:7b"
    cpu = {"memory": {"total_gb": 8, "available_gb": 6}, "gpus": [], "runtimes": []}
    assert recommend(cpu)["budget"]["fast"] == 0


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
