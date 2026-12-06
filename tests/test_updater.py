"""The updater against a fake GitHub release server: signatures, checksums, timing, install and rollback."""
from __future__ import annotations

import base64
import json
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fake_release_server  # noqa: E402
import sign_release  # noqa: E402

from tandem import db  # noqa: E402
from tandem.system import updater  # noqa: E402

NEW = "99.0.0"
posix = pytest.mark.skipif(sys.platform == "win32", reason="runs a shell script as the fake AppImage")


def _key():
    k = Ed25519PrivateKey.generate()
    raw = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    return base64.b64encode(raw).decode(), pub


@pytest.fixture
def rel(tmp_path, monkeypatch):
    """A signed release 99.0.0 with an "AppImage" served locally, and Tandem pointed at it."""
    home = tmp_path / "home"
    monkeypatch.setenv("TANDEM_HOME", str(home))
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / f"Tandem-{NEW}-x86_64.AppImage").write_bytes(b"#!/bin/sh\nexit 0\n" + b"x" * 5000)
    priv, pub = _key()
    srv = fake_release_server.serve(dist)
    base = f"http://127.0.0.1:{srv.server_port}/releases/latest/download"
    monkeypatch.setenv("TANDEM_UPDATE_SIGNING_KEY", priv)
    assert sign_release.main(dist, f"v{NEW}", "Faster and calmer.", public_key=pub, url=base) == 0
    monkeypatch.setenv("TANDEM_UPDATE_URL", base + "/latest.json")
    monkeypatch.setenv("TANDEM_UPDATE_KEY", pub)
    monkeypatch.setattr(updater, "kind", lambda: "appimage")
    conn = db.connect(embed_dim=4)  # a real database, for the backup and the audit log
    conn.close()
    yield SimpleNamespace(dist=dist, base=base, pub=pub, priv=priv, home=home, srv=srv)
    srv.shutdown()


def _events(home) -> list[str]:
    c = sqlite3.connect(home / "tandem.db")
    try:
        return [r[0] for r in c.execute("SELECT event FROM audit_log WHERE actor='updater' ORDER BY id")]
    finally:
        c.close()


def test_a_signed_newer_release_is_offered_and_downloaded(rel):
    s = updater.check()
    assert s["available"] == NEW and s["installable"] and not s["error"]
    assert updater.view()["notes"] == "Faster and calmer."
    p = updater.download()
    assert p.read_bytes() == (rel.dist / f"Tandem-{NEW}-x86_64.AppImage").read_bytes()
    assert _events(rel.home) == ["update_available", "update_downloaded"]


def test_the_second_check_asks_with_the_etag(rel):
    updater.check()
    etag = updater.state()["etag"]
    assert etag
    (rel.dist / "latest.json.sig").write_bytes(b"garbage")  # a 304 never re-reads the signature
    assert updater.check()["available"] == NEW


def test_a_bad_signature_is_refused(rel):
    other, _ = _key()
    m = (rel.dist / "latest.json").read_bytes()
    k = Ed25519PrivateKey.from_private_bytes(base64.b64decode(other))
    (rel.dist / "latest.json.sig").write_bytes(base64.b64encode(k.sign(m)))
    s = updater.check()
    assert not s["available"] and "signature" in s["error"]
    assert "update_rejected" in _events(rel.home)


def test_a_tampered_manifest_is_refused(rel):
    m = json.loads((rel.dist / "latest.json").read_text())
    m["assets"]["appimage"]["url"] = "https://evil.example/x"
    (rel.dist / "latest.json").write_text(json.dumps(m))
    assert not updater.check()["available"]


def test_a_wrong_checksum_is_deleted(rel):
    updater.check()
    (rel.dist / f"Tandem-{NEW}-x86_64.AppImage").write_bytes(b"#!/bin/sh\nexit 0\n" + b"y" * 5000)
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.download()
    assert not list((rel.home / "updates").glob("Tandem-*"))


def test_a_bad_download_is_not_retried_every_minute(rel, monkeypatch):
    import asyncio
    updater.check()
    (rel.dist / f"Tandem-{NEW}-x86_64.AppImage").write_bytes(b"#!/bin/sh\nexit 0\n" + b"y" * 5000)
    tries = []
    real = updater.download
    monkeypatch.setattr(updater, "download", lambda: (tries.append(1), real())[1])
    u = updater.Updater(SimpleNamespace(cfg=SimpleNamespace(updates=SimpleNamespace(mode="ask", check_hours=6)),
                                        running={}, last_activity=0, holding=False), quit_service=None)
    asyncio.run(u.tick())
    asyncio.run(u.tick())
    assert len(tries) == 1 and "checksum" in updater.view()["error"]
    updater.save_state(checked_at=0)  # the next scheduled check clears it and tries again
    asyncio.run(u.tick())
    assert len(tries) == 2


def test_a_truncated_download_is_deleted(rel):
    updater.check()
    (rel.dist / f"Tandem-{NEW}-x86_64.AppImage").write_bytes(b"#!/bin/sh\n")
    with pytest.raises(updater.UpdateError):
        updater.download()
    assert not list((rel.home / "updates").glob("Tandem-*"))


def test_a_file_from_elsewhere_is_never_fetched(rel, monkeypatch):
    updater.check()
    s = updater.state()
    s["manifest"]["assets"]["appimage"]["url"] = "https://evil.example/Tandem.AppImage"
    updater.save_state(manifest=s["manifest"])
    with pytest.raises(updater.UpdateError, match="doesn't download from"):
        updater.download()


def test_no_network_is_a_quiet_note(rel, monkeypatch):
    monkeypatch.setenv("TANDEM_UPDATE_URL", "http://127.0.0.1:9/latest.json")
    s = updater.check()
    assert s["error"].startswith("couldn't reach GitHub") and not s.get("available")
    assert "update_rejected" not in _events(rel.home)


def test_an_older_or_equal_release_is_not_offered(rel, monkeypatch):
    monkeypatch.setattr(updater.resources, "version", lambda: NEW)
    assert not updater.check()["available"]


def test_too_old_to_update_directly_only_notifies(rel, monkeypatch):
    monkeypatch.setattr(updater.resources, "version", lambda: "0.9.0")
    s = updater.check()
    assert s["available"] == NEW and not s["installable"]


def test_it_waits_for_idle_and_never_interrupts_a_task(rel):
    updater.check()
    conn = db.connect(embed_dim=4)
    d = SimpleNamespace(running={"t1": object()}, last_activity=0, conn=conn)
    assert not updater.due(d, "auto")
    d.running = {}
    assert updater.due(d, "auto")
    assert not updater.due(d, "ask")
    d.last_activity = time.time()
    assert not updater.due(d, "auto")
    updater.save_state(when="now")
    assert updater.due(d, "ask")
    d.running = {"t1": object()}
    assert not updater.due(d, "auto")  # even "now" waits for the cancelled tasks to wind down
    d.running = {}
    updater.save_state(when=time.time() + 3600)
    assert not updater.due(d, "auto")
    updater.save_state(when=None, skip=NEW)
    d.last_activity = 0
    assert not updater.due(d, "auto")
    conn.close()


def test_a_pending_approval_holds_the_update(rel):
    updater.check()
    conn = db.connect(embed_dim=4)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("INSERT INTO approvals (id, run_id, tool, args, risk_tier, status, created_at)"
                 " VALUES ('a1','r1','shell','{}','high','pending','x')")
    d = SimpleNamespace(running={}, last_activity=0, conn=conn)
    assert not updater.due(d, "auto")
    conn.close()


def _install(rel, tmp_path, monkeypatch, new_starts: bool):
    """Old AppImage in place; the update swaps it, the new version migrates the db, then is healthy or not."""
    app = tmp_path / "Tandem.AppImage"
    app.write_bytes(b"#!/bin/sh\nexit 0\nOLD")
    app.chmod(0o755)
    monkeypatch.setenv("APPIMAGE", str(app))
    c = sqlite3.connect(rel.home / "tandem.db")
    c.execute("CREATE TABLE IF NOT EXISTS chats_kept (x)")
    c.execute("INSERT INTO chats_kept VALUES ('my chat')")
    c.commit()
    c.close()
    updater.check()
    pending = updater.prepare(7790)
    assert Path(pending["db_backup"]).is_file() and Path(pending["previous"]).read_bytes() == app.read_bytes()
    finisher = updater.swap(pending)
    assert finisher[:3] == [str(app), "update", "--finish"]
    assert app.read_bytes().startswith(b"#!/bin/sh\nexit 0\nxxx")

    c = sqlite3.connect(rel.home / "tandem.db")  # what the new version's migration does
    c.execute(f"PRAGMA user_version={db.VERSION + 1}")
    c.execute("DELETE FROM chats_kept")
    c.commit()
    c.close()
    monkeypatch.setattr(updater, "_wait_gone", lambda *a, **k: None)
    monkeypatch.setattr(updater, "_stop_service", lambda port: None)
    monkeypatch.setattr(updater, "_healthy", lambda port, v, t: new_starts)
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: None)
    from tandem.system import desktop
    monkeypatch.setattr(desktop, "ensure_daemon", lambda port: True)
    return app, updater.finish(None, 7790)


@posix
def test_a_healthy_update_finishes_and_can_be_undone(rel, tmp_path, monkeypatch):
    app, ok = _install(rel, tmp_path, monkeypatch, new_starts=True)
    assert ok and updater.view()["can_rollback"] and not updater.view()["available"]
    assert "update_applied" in _events(rel.home)
    assert updater.rollback(why="you asked")
    assert app.read_bytes() == b"#!/bin/sh\nexit 0\nOLD"
    c = sqlite3.connect(rel.home / "tandem.db")
    assert c.execute("SELECT x FROM chats_kept").fetchall() == [("my chat",)]
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.VERSION
    c.close()


@posix
def test_a_failed_health_check_rolls_back_app_and_database(rel, tmp_path, monkeypatch):
    app, ok = _install(rel, tmp_path, monkeypatch, new_starts=False)
    assert not ok
    assert app.read_bytes() == b"#!/bin/sh\nexit 0\nOLD"
    c = sqlite3.connect(rel.home / "tandem.db")
    assert c.execute("SELECT x FROM chats_kept").fetchall() == [("my chat",)]
    c.close()
    v = updater.view()
    assert "went back to" in v["error"] and v["skipped"]  # this version isn't offered again on its own
    assert "update_rolled_back" in _events(rel.home)


@posix
def test_a_failing_selftest_changes_nothing(rel, tmp_path, monkeypatch):
    (rel.dist / f"Tandem-{NEW}-x86_64.AppImage").write_bytes(b"#!/bin/sh\necho broken; exit 3\n" + b"x" * 5000)
    monkeypatch.setenv("TANDEM_UPDATE_SIGNING_KEY", rel.priv)
    sign_release.main(rel.dist, f"v{NEW}", public_key=rel.pub, url=rel.base)
    app = tmp_path / "Tandem.AppImage"
    app.write_bytes(b"OLD")
    monkeypatch.setenv("APPIMAGE", str(app))
    updater.check()
    with pytest.raises(updater.UpdateError, match="self-test"):
        updater.prepare(7790)
    assert app.read_bytes() == b"OLD" and not updater.state().get("pending")


def test_a_source_checkout_only_notifies(rel, monkeypatch):
    monkeypatch.setattr(updater, "kind", lambda: "source")
    s = updater.check()
    assert s["available"] == NEW and not s["installable"]


def test_selftest_migrates_a_copy_of_the_database(tmp_path, monkeypatch, capsys):
    from tandem import cli
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path / "h"))
    old = tmp_path / "copy.db"
    c = db.connect(old, embed_dim=4)
    c.execute("DROP TABLE claude_code_runs")  # undo the newest migration: a real format-9 database
    c.execute(f"PRAGMA user_version={db.VERSION - 1}")
    c.close()
    rc = cli.main(["selftest", "--db", str(old)])
    out = capsys.readouterr().out
    assert rc in (0, 1)  # 1 only when sqlite-vec isn't available here
    assert '"db_format": %d' % db.VERSION in out
    (tmp_path / "bad.db").write_bytes(b"not a database" * 100)
    assert cli.main(["selftest", "--db", str(tmp_path / "bad.db")]) == 1
    assert "db_error" in capsys.readouterr().out


def test_signing_refuses_a_missing_or_foreign_key(tmp_path, monkeypatch):
    (tmp_path / "Tandem-1.2.3-x86_64.AppImage").write_bytes(b"x")
    monkeypatch.delenv("TANDEM_UPDATE_SIGNING_KEY", raising=False)
    assert sign_release.main(tmp_path, "v1.2.3") == 1
    monkeypatch.setenv("TANDEM_UPDATE_SIGNING_KEY", _key()[0])
    assert sign_release.main(tmp_path, "v1.2.3") == 1  # not the key the app trusts
    assert not (tmp_path / "latest.json").exists()


def test_the_app_shows_and_schedules_updates(rel, tmp_path):
    from fastapi.testclient import TestClient
    from evals.harness import make_cfg
    from tandem import config
    from tandem.web.app import create_app, token
    config.save(make_cfg(tmp_path, {}))
    cl = TestClient(create_app(db.connect(embed_dim=4)))
    assert cl.get("/api/update").status_code == 401
    cl.headers["X-Tandem-Token"] = token()
    assert cl.get("/api/status").json()["version"] == updater.resources.version()
    assert cl.post("/api/update/install", json={"when": "now"}).status_code == 409  # nothing to install yet
    v = cl.post("/api/update/check").json()
    assert v["available"] == NEW and v["notes"] == "Faster and calmer."
    assert cl.post("/api/update/install", json={"when": "soon"}).status_code == 400
    assert cl.post("/api/update/install", json={"when": "tonight"}).json()["when"] > time.time()
    assert cl.post("/api/update/install", json={"when": "skip"}).json()["skipped"]
    assert not cl.post("/api/update/install", json={"when": "now"}).json()["skipped"]  # choosing it again un-skips
    assert cl.post("/api/settings", json={"updates": "ask"}).status_code == 200
    assert config.load().updates.mode == "ask"
    assert cl.post("/api/settings", json={"updates": "sometimes"}).status_code == 400


def test_in_the_flatpak_tandem_starts_the_installed_build_with_its_settings(monkeypatch, tmp_path):
    from tandem.system import desktop
    monkeypatch.setenv("FLATPAK_ID", "io.github.kaorii_ako.Tandem")
    monkeypatch.setenv("TANDEM_UPDATE_URL", "http://127.0.0.1:1/x")
    argv = desktop.self_argv("up", "--port", "7796")
    assert argv[:4] == ["flatpak-spawn", "--host", "flatpak", "run"] and argv[-3:] == ["up", "--port", "7796"]
    assert any(a.startswith("--env=TANDEM_HOME=") for a in argv)
    assert "--env=TANDEM_UPDATE_URL=http://127.0.0.1:1/x" in argv
    p = {"kind": "flatpak", "port": 7796, "artifact": str(tmp_path / "a.flatpak")}
    monkeypatch.setattr(updater, "_run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    fin = updater.swap(p)
    assert "--pid" not in fin and fin[-4:] == ["update", "--finish", "--port", "7796"]


def test_update_now_that_cant_happen_lets_tasks_start_again(rel):
    import asyncio
    updater.check()
    updater.save_state(when="now", download_failed=True)
    d = SimpleNamespace(cfg=SimpleNamespace(updates=SimpleNamespace(mode="off", check_hours=6)), running={},
                        last_activity=0, holding=True)
    asyncio.run(updater.Updater(d, quit_service=None).tick())
    assert not d.holding


def test_off_never_downloads_by_itself(rel, monkeypatch):
    import asyncio
    updater.check()
    monkeypatch.setattr(updater, "download", lambda: pytest.fail("downloaded with updates off"))
    d = SimpleNamespace(cfg=SimpleNamespace(updates=SimpleNamespace(mode="off", check_hours=6)), running={},
                        last_activity=0, holding=False)
    asyncio.run(updater.Updater(d, quit_service=None).tick())


@posix
def test_a_read_only_app_folder_fails_before_anything_changes(rel, tmp_path, monkeypatch):
    ro = tmp_path / "opt"
    ro.mkdir()
    app = ro / "Tandem.AppImage"
    app.write_bytes(b"#!/bin/sh\nexit 0\nOLD")
    app.chmod(0o755)
    ro.chmod(0o555)
    monkeypatch.setenv("APPIMAGE", str(app))
    updater.check()
    try:
        with pytest.raises(updater.UpdateError, match="can't write next to"):
            updater.prepare(7790)
    finally:
        ro.chmod(0o755)
    assert app.read_bytes().endswith(b"OLD") and sorted(p.name for p in ro.iterdir()) == ["Tandem.AppImage"]


def test_the_beta_channel_reads_pre_releases(rel, monkeypatch):
    import httpx
    from tandem import config
    from evals.harness import make_cfg
    cfg = make_cfg(rel.home, {})
    cfg.updates.channel = "beta"
    config.save(cfg)
    monkeypatch.delenv("TANDEM_UPDATE_URL")
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if "api.github.com" in str(req.url):
            if req.headers.get("if-none-match") == "L1":
                return httpx.Response(304)
            return httpx.Response(200, headers={"etag": "L1"}, json=[
                {"draft": True, "assets": [{"name": "latest.json", "browser_download_url": "https://x/draft/latest.json"}]},
                {"prerelease": True, "assets": [{"name": "latest.json", "browser_download_url": rel.base + "/latest.json"}]}])
        return httpx.Response(200, content=httpx.get(str(req.url)).content)

    c = httpx.Client(transport=httpx.MockTransport(handler))
    assert updater.check(c)["available"] == NEW
    assert updater.check(c)["available"] == NEW
    assert calls[0].startswith("https://api.github.com/") and "draft" not in " ".join(calls)


def test_pre_releases_order_below_the_final_release():
    k = updater.version_key
    assert k("1.2.9") < k("v1.3.0a1") < k("1.3.0-beta.1") < k("1.3.0b2") < k("1.3.0-rc.1") < k("1.3.0") < k("1.3.0.1")
    assert k("v1.3.0-beta.1") == k("1.3.0b1") and k("1.3") == k("1.3.0.0")
    with pytest.raises(updater.UpdateError):
        k("1.3.0-nightly")


def test_a_skipped_version_never_holds_tasks(rel):
    import asyncio
    updater.check()
    updater.save_state(when="now", skip=NEW)
    d = SimpleNamespace(cfg=SimpleNamespace(updates=SimpleNamespace(mode="off", check_hours=6)), running={},
                        last_activity=0, holding=True)
    asyncio.run(updater.Updater(d, quit_service=None).tick())
    assert not d.holding


def test_a_beta_list_without_manifests_is_not_an_attack(rel, monkeypatch):
    import httpx
    from tandem import config
    from evals.harness import make_cfg
    cfg = make_cfg(rel.home, {})
    cfg.updates.channel = "beta"
    config.save(cfg)
    monkeypatch.delenv("TANDEM_UPDATE_URL")
    monkeypatch.setattr(updater, "_audit", lambda *a: pytest.fail("logged as a rejected update"))
    c = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])))
    assert updater.check(c)["error"] == "no release has an update manifest yet"
