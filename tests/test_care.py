"""Backups and restore, chat export, the problem report and the health checks."""
import zipfile

import pytest
from conftest import private_mode
from fastapi.testclient import TestClient

from evals.harness import make_cfg
from tandem import care, config, db, vault
from tandem.web.app import create_app, token


@pytest.fixture
def live(tandem_home, tmp_path):
    config.save(make_cfg(tmp_path, {}))
    conn = db.connect(tandem_home / "tandem.db", embed_dim=4)
    c = TestClient(create_app(conn))
    c.headers["X-Tandem-Token"] = token()
    return c, conn


def chat(c, conn, text):
    th = c.post("/api/threads", json={}).json()["id"]
    conn.execute("INSERT INTO chat (role, text, thread_id, created_at) VALUES ('user', ?, ?, '2026-12-05T10:00:00')",
                 (text, th))
    return th


def test_backup_then_restore_brings_chats_back(live, tandem_home):
    c, conn = live
    chat(c, conn, "keep me")
    vault.set_secret("TANDEM_TEST_TOKEN", "s3cret-value")
    b = c.post("/api/care/backup").json()
    p = care.backups() / b["name"]
    assert private_mode(p)
    with zipfile.ZipFile(p) as z:
        assert {"tandem.db", "tandem.yaml", "secrets.json", "vault.key"} <= set(z.namelist())
    assert c.get(f"/api/care/backup/{b['name']}").status_code == 200
    assert c.get("/api/care/backup/..%2Ftandem.yaml").status_code == 404

    conn.execute("DELETE FROM chat")
    assert c.post("/api/care/restore", json={"name": b["name"]}).json() == {"restarting": False}
    conn.close()
    old = care.finish_restore()
    assert (old / "tandem.db").exists()
    again = db.connect(tandem_home / "tandem.db", embed_dim=4)
    assert [r[0] for r in again.execute("SELECT text FROM chat")] == ["keep me"]
    assert vault.unseal(vault._read()["TANDEM_TEST_TOKEN"]) == "s3cret-value"
    assert care.finish_restore() is None
    import sqlite3
    before = sqlite3.connect(old / "tandem.db")  # the restore replaced the database these were logged to
    assert {r[0] for r in before.execute("SELECT event FROM audit_log")} >= {"backup_made", "restore_staged"}
    before.close()


def test_restore_refuses_anything_but_a_backup(tandem_home):
    bad = care.backups() / "tandem-backup-1.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("tandem.db", "x")
        z.writestr("../evil.sh", "rm -rf ~")
    with pytest.raises(ValueError, match="isn't a Tandem backup"):
        care.stage_restore(bad)
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("tandem.db", "not a database")
    with pytest.raises(ValueError, match="damaged"):
        care.stage_restore(bad)
    assert not (tandem_home / "restore").exists()
    (tandem_home / "restore").mkdir()
    (tandem_home / "restore" / "tandem.db").write_text("left behind")
    assert care.finish_restore() is None and not (tandem_home / "restore").exists()
    (care.backups() / "tandem-backup-2.zip").write_text("nope")
    with pytest.raises(ValueError, match="isn't a Tandem backup"):
        care.stage_restore(care.backups() / "tandem-backup-2.zip")


def test_a_chat_exports_as_markdown(live):
    c, conn = live
    th = chat(c, conn, "what is **2+2**?")
    r = c.get(f"/api/threads/{th}/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "**You** · 2026-12-05 10:00" in r.text and "what is **2+2**?" in r.text
    assert c.get("/api/threads/nope/export").status_code == 404
    c.post(f"/api/threads/{th}", json={"title": "日本語 notes"})
    r = c.get(f"/api/threads/{th}/export")
    assert r.status_code == 200 and "filename*=UTF-8''" in r.headers["content-disposition"]


def test_report_has_no_secrets(live, tandem_home):
    c, conn = live
    chat(c, conn, "private chat text")
    cfg = config.load()
    cfg.mcp_servers = [config.McpServer(name="gh", command="gh-mcp", args=["--token=hunter3hunter3"],
                                        env={"GH_PAT": "hunter2hunter2"})]
    config.save(cfg)
    (tandem_home / "tandem.log").write_text("started\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789ABCDEF\n"
                                            "telegram token=123456789:AAH-secretsecret\n")
    r = c.post("/api/care/report").json()
    with zipfile.ZipFile(tandem_home / "reports" / r["name"]) as z:
        blob = "\n".join(z.read(n).decode() for n in z.namelist())
        assert {"about.json", "health.json", "hardware.json", "tandem.yaml", "logs/tandem.log"} <= set(z.namelist())
    assert "hunter2" not in blob and "hunter3" not in blob and "AAH-secret" not in blob and "abcdefghijklmnopqrstuvwxyz0123" not in blob
    assert "private chat text" not in blob and "started" in blob
    assert c.get(f"/api/care/report/{r['name']}").status_code == 200


def test_health_says_what_is_wrong_and_where_to_fix_it(tmp_path):
    cfg = make_cfg(tmp_path, {})
    hw = {"gpus": [], "disk": {"free_gb": 3}, "tools": {"podman": False, "docker": False}}
    got = {x["id"]: x for x in care.health(cfg, hw, model_ok=False, killed=True)}
    assert got["kill"]["fix"] == "release"
    assert not got["model"]["ok"] and got["model"]["fix"] == "models" and "tandem llama start" in got["model"]["detail"]
    assert not got["gpu"]["ok"] and not got["disk"]["ok"] and not got["sandbox"]["ok"]
    hw = {"gpus": [{"name": "RX 6800 XT", "vram_gb": 16}], "disk": {"free_gb": 300}, "tools": {"podman": True}}
    assert all(x["ok"] for x in care.health(cfg, hw, model_ok=True, killed=False))


def test_health_endpoint_runs_offline(live, monkeypatch):
    c, _ = live
    from tandem.system import detect
    monkeypatch.setattr(detect, "hardware", lambda env: {"gpus": [], "disk": {"free_gb": 50}, "tools": {}})
    d = c.get("/api/care").json()
    assert {x["id"] for x in d["checks"]} >= {"model", "gpu", "disk", "sandbox"} and d["backups"] == []
