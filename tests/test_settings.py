"""Settings the app can edit: alert and account config (names only), the encrypted secret store, stock rules."""
from conftest import private_mode
import asyncio
import sys
import os

import pytest
from fastapi.testclient import TestClient

from evals.harness import make_cfg
from tandem import config, db, sandbox, vault
from tandem.web.app import create_app, token


@pytest.fixture
def c(tmp_path):
    config.save(make_cfg(tmp_path, {}))
    cl = TestClient(create_app(db.connect(embed_dim=4)))
    cl.headers["X-Tandem-Token"] = token()
    return cl


def test_alert_settings(c):
    r = c.post("/api/settings/notify", json={"telegram_chat_id": "123456", "events": ["approval", "claude"]})
    assert r.status_code == 200 and r.json()["telegram_chat_id"] == "123456"
    assert config.load().notify.events == ["approval", "claude"]
    for bad in [{"telegram_chat_id": "@me"}, {"ntfy_server": "http://ntfy.sh"}, {"discord_token_env": "lower-case"},
                {"events": ["everything"]}, {"surprise": 1}]:
        assert c.post("/api/settings/notify", json=bad).status_code == 400, bad
    s = c.get("/api/settings").json()
    assert s["notify"]["telegram_token_env"] == "TANDEM_TELEGRAM_BOT_TOKEN"  # sensible default names
    assert s["env"]["TANDEM_TELEGRAM_BOT_TOKEN"] == {"set": False, "stored": False}


def test_account_settings(c):
    ok = {"github_repos": ["kaorii-ako/tandem"], "linear_team": "KAO",
          "google_client_id": "123-abc.apps.googleusercontent.com"}
    assert c.post("/api/settings/connectors", json=ok).json()["linear_team"] == "KAO"
    for bad in [{"github_repos": ["not a repo"]}, {"google_client_id": "nope"}, {"linear_team": "kao team"}]:
        assert c.post("/api/settings/connectors", json=bad).status_code == 400, bad


def test_stock_rules(c):
    r = c.post("/api/stocks/rules", json={"risk_pct": 0.5, "allow_shorts": True, "enabled": True})
    assert r.status_code == 200 and config.load().stocks.risk_pct == 0.5 and config.load().stocks.allow_shorts
    assert config.load().stocks.enabled is False  # turned on only by its own switch
    for bad in [{"risk_pct": 5}, {"daily_after": "25:00"}, {"benchmark": "bad symbol"}]:
        assert c.post("/api/stocks/rules", json=bad).status_code == 400, bad


def test_secrets_are_encrypted_loaded_and_never_shown(c, monkeypatch):
    monkeypatch.delenv("TANDEM_TELEGRAM_BOT_TOKEN", raising=False)
    r = c.post("/api/settings/secrets", json={"name": "TANDEM_TELEGRAM_BOT_TOKEN", "value": "123:abc-secret"})
    assert r.json()["TANDEM_TELEGRAM_BOT_TOKEN"] == {"set": True, "stored": True} and "abc-secret" not in r.text
    raw = (config.home() / "secrets.json").read_text()
    assert "abc-secret" not in raw and private_mode(config.home() / "secrets.json")
    assert os.environ["TANDEM_TELEGRAM_BOT_TOKEN"] == "123:abc-secret"  # usable without a restart
    del os.environ["TANDEM_TELEGRAM_BOT_TOKEN"]
    assert vault.load_into_env() == ["TANDEM_TELEGRAM_BOT_TOKEN"]  # what `tandem up` does at start
    assert c.post("/api/settings/secrets", json={"name": "bad name", "value": "x"}).status_code == 400
    assert c.post("/api/settings/secrets", json={"name": "TANDEM_TELEGRAM_BOT_TOKEN"}).json()[
        "TANDEM_TELEGRAM_BOT_TOKEN"] == {"set": False, "stored": False}
    audit = c.get("/api/audit?n=10").json()["entries"]
    assert any(e["event"] == "secret_saved" for e in audit) and not any("abc-secret" in e["data"] for e in audit)


def test_host_commands_never_see_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_leak")
    monkeypatch.setenv("MY_SERVICE_PASSWORD", "hunter2")
    monkeypatch.setenv("HARMLESS", "yes")
    vault.set_secret("CUSTOM_STORED", "stored-value")
    code, out = asyncio.run(sandbox.run_cmd([sys.executable, "-c", "import os; print(chr(10).join(f'{k}={v}' for k, v in os.environ.items()))"], tmp_path, timeout=10))
    assert code == 0 and "HARMLESS=yes" in out
    for leak in ("ghp_leak", "hunter2", "stored-value"):
        assert leak not in out


def test_secret_cli(tmp_path, monkeypatch, capsys):
    import io
    from tandem import cli
    config.save(make_cfg(tmp_path, {}))
    monkeypatch.setattr("sys.stdin", io.StringIO("ntfy-topic-long-random\n"))
    assert cli.main(["secret", "set", "TANDEM_NTFY_TOPIC", "--stdin"]) == 0
    assert cli.main(["secret", "list"]) == 0
    assert "TANDEM_NTFY_TOPIC" in capsys.readouterr().out
    assert cli.main(["secret", "delete", "TANDEM_NTFY_TOPIC"]) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO("x\n"))
    assert cli.main(["secret", "set", "lowercase", "--stdin"]) == 1


def test_folder_access_settings(c, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    r = c.post("/api/settings/folders", json={"path": str(proj), "level": "L0"})
    assert r.status_code == 200
    assert [(a.path, a.level) for a in config.load().autonomy if a.path == str(proj.resolve())] == [(str(proj.resolve()), "L0")]
    c.post("/api/settings/folders", json={"path": str(proj), "level": "L1"})  # change in place, no duplicate
    assert [a.level for a in config.load().autonomy if a.path == str(proj.resolve())] == ["L1"]
    for bad in [{"path": str(proj), "level": "L2"}, {"path": str(tmp_path / "nope")}, {"path": "/"}]:
        assert c.post("/api/settings/folders", json=bad).status_code == 400, bad
    c.post("/api/settings/folders", json={"path": str(proj), "remove": True})
    assert all(a.path != str(proj.resolve()) for a in config.load().autonomy)


def test_keep_awake_toggle(c):
    assert c.get("/api/settings").json()["keep_awake"] is True
    c.post("/api/settings", json={"keep_awake": False})
    assert config.load().daemon.keep_awake is False


def test_claude_code_settings_status_is_path_only_and_verify_requires_confirmation(c, monkeypatch):
    from tandem.models import claude_code
    from tandem.system import claude_auth

    cfg = config.load()
    cfg.claude.backend = "claude_code"
    config.save(cfg)
    monkeypatch.setattr(claude_auth, "status", lambda _: pytest.fail("API status inspected credentials"))
    monkeypatch.setattr(claude_code, "status", lambda _: {
        "backend": "claude_code", "executable": "/fake/path/claude"})

    assert c.get("/api/claude/status").json() == {
        "backend": "claude_code", "executable": "/fake/path/claude"}
    assert c.get("/api/settings").json()["claude_status"]["executable"] == "/fake/path/claude"
    assert c.post("/api/claude/verify", json={"confirm_real_request": False}).status_code == 400
    assert c.post("/api/claude/login", json={"kind": "account"}).status_code == 400


def test_claude_code_backend_is_refused_when_public_mode_is_on(c):
    cfg = config.load()
    cfg.public.enabled = True
    config.save(cfg)

    assert c.post("/api/settings", json={"claude_backend": "claude_code"}).status_code == 400
    assert config.load().claude.backend == "api"


def test_models_view_rereads_hardware(c, monkeypatch):
    """A profile saved before a GPU was detectable must not hide it; the view shows live GPU and RAM use."""
    from tandem.system import detect
    mem = {"total_gb": 30.5, "available_gb": 22.0}
    monkeypatch.setattr(detect, "hardware", lambda *a: {"memory": mem, "gpus": []})
    async def no_rt():
        return []
    monkeypatch.setattr(detect, "runtimes", no_rt)
    assert "CPU" in c.get("/api/models").json()["recommendations"]["budget"]["where"]  # saves a GPU-less profile
    gpu = {"vendor": "amd", "name": "RX 6800", "vram_gb": 16.0, "used_gb": 3.2, "driver": "", "unified": False}
    monkeypatch.setattr(detect, "hardware", lambda *a: {"memory": mem, "gpus": [gpu]})
    d = c.get("/api/models").json()
    assert d["hardware"]["gpus"][0]["used_gb"] == 3.2
    assert "RX 6800" in d["recommendations"]["budget"]["where"]


def test_tasks_refuse_folders_without_access(c, tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    r = c.post("/api/chat", json={"text": "read it", "scope": str(d)})
    assert r.status_code == 400 and "Folder access" in r.json()["detail"]
    assert c.post("/api/settings/folders", json={"path": str(d), "level": "L0"}).status_code == 200
    assert c.post("/api/chat", json={"text": "read it", "scope": str(d)}).status_code == 200


def test_a_broken_settings_file_or_database_is_explained_not_a_traceback(c, tmp_path, capsys):
    from tandem import cli
    good = config.config_path().read_text()
    config.config_path().write_text(good + "\nnot_a_setting: 1\n")
    assert cli.main(["status"]) == 2
    err = capsys.readouterr().err
    assert "settings file" in err and "not_a_setting" in err and "Traceback" not in err
    r = c.get("/api/status")
    assert r.status_code == 503 and "settings file" in r.json()["error"]
    assert "settings file" in c.get("/app").text
    config.config_path().write_text(good)

    bad = tmp_path / "garbage.db"
    bad.write_bytes(b"this is not sqlite" * 100)
    with pytest.raises(config.Problem, match="can't be opened"):
        db.connect(bad, embed_dim=4)
    newer = tmp_path / "newer.db"
    db.connect(newer, embed_dim=4).execute(f"PRAGMA user_version={db.VERSION + 1}")
    with pytest.raises(config.Problem, match="newer version"):
        db.connect(newer, embed_dim=4)


def test_settings_are_written_atomically(tmp_path):
    p = tmp_path / "t.yaml"
    config.save(make_cfg(tmp_path, {}), p)
    config.save(make_cfg(tmp_path, {}), p)
    assert p.with_suffix(".yaml.bak").exists() and not list(tmp_path.glob(".t.yaml.*.tmp"))
