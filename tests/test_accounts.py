"""Public mode, part 2: each person's own model account, two-factor sign-in, password changes, user admin."""
from conftest import private_mode
import asyncio
import os
import time

import pytest
from fastapi.testclient import TestClient

from evals.harness import make_cfg, make_ctx
from tandem import auth, config, db, tasks, vault
from tandem.agent.loop import run_task
from tandem.models import accounts, cost, fake
from tandem.web.app import create_app

PW = "correct horse battery"
KEY = "sk-test-0123456789abcdef"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Tests never need the network: api.openai.com resolves to a public address."""
    import socket
    real = socket.getaddrinfo

    def fake(host, port, *a, **k):
        if host == "api.openai.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("104.18.7.192", port))]
        return real(host, port, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", fake)


@pytest.fixture
def setup(tmp_path):
    cfg = make_cfg(tmp_path, {})
    cfg.claude.ask_first = True
    cfg.public.enabled = True
    cfg.public.hosts = ["tandem.example.com"]
    cfg.public.secure_cookies = False
    config.save(cfg)
    conn = db.connect(embed_dim=4)
    auth.create_user(conn, "admin", PW, admin=True)
    auth.create_user(conn, "alice", PW)
    return conn, cfg


def client(conn, who, code=""):
    c = TestClient(create_app(conn))
    r = c.post("/api/auth/login", json={"username": who, "password": PW, "code": code})
    assert r.status_code == 200, r.text
    c.headers["X-Tandem-Token"] = r.json()["csrf"]
    return c


def alice(conn):
    return auth.authenticate(conn, "alice", PW)


def save_acc(conn, uid, **kw):
    args = dict(provider="openai", model="gpt-5.1-codex", api_key=KEY, base_url="https://api.openai.com/v1",
                in_per_mtok=1.25, out_per_mtok=10, daily_usd=1.0, actor="human:test")
    return accounts.save(conn, uid, **{**args, **kw})


# ---------- vault ----------

def test_vault_round_trip_and_key_file():
    tok = vault.seal("secret value")
    assert "secret value" not in tok and vault.unseal(tok) == "secret value"
    p = config.home() / "vault.key"
    assert private_mode(p)
    with pytest.raises(ValueError):
        vault.unseal(tok[:-4] + "AAAA")


# ---------- model accounts ----------

def test_saving_a_model_account(setup):
    conn, _ = setup
    uid = alice(conn).id
    for bad in [dict(provider="aol"), dict(base_url="http://api.openai.com/v1"), dict(model="bad model!"),
                dict(in_per_mtok=0), dict(daily_usd=5000), dict(api_key="short")]:
        with pytest.raises(ValueError):
            save_acc(conn, uid, **bad)
    acc = save_acc(conn, uid)
    assert acc.view() == {"provider": "openai", "model": "gpt-5.1-codex", "base_url": "https://api.openai.com/v1",
                          "in_per_mtok": 1.25, "out_per_mtok": 10, "daily_usd": 1.0, "key_hint": "…cdef"}
    stored = conn.execute("SELECT key_enc FROM user_models").fetchone()[0]
    assert KEY not in stored and accounts.api_key(conn, uid) == KEY
    save_acc(conn, uid, model="gpt-5.1", api_key="")  # changing the model keeps the key
    assert accounts.api_key(conn, uid) == KEY and accounts.get(conn, uid).model == "gpt-5.1"
    a = save_acc(conn, uid, provider="anthropic", model="claude-sonnet-5-5", base_url="ignored")
    assert a.base_url == ""
    assert not any(KEY in r["data"] for r in conn.execute("SELECT data FROM audit_log"))


def test_guest_tasks_use_their_own_account_with_their_own_yes(setup, monkeypatch):
    conn, cfg = setup
    uid = alice(conn).id
    own = fake.FakeClient([fake.finish("done on alice's account")])
    monkeypatch.setattr(accounts, "client", lambda conn_, acc, cfg_: own)
    ctx, clients = make_ctx(conn, cfg, local=["bad_json", "bad_json"], claude=[{"finish": "admin's claude"}])

    tid = tasks.create(conn, "hard thing", owner_id=uid)
    assert asyncio.run(run_task(ctx, tid)) == "held_for_claude"
    assert "no model account yet" in tasks.get(conn, tid)["result"]

    save_acc(conn, uid)
    tasks.set_status(conn, tid, "queued")
    ctx.gw.clients["local"] = fake.FakeClient([fake.bad_json(), fake.bad_json()])
    assert asyncio.run(run_task(ctx, tid)) == "held_for_claude"
    assert "waiting for your OK to use your gpt-5.1-codex account" in tasks.get(conn, tid)["result"]

    tasks.allow_claude(conn, tid, "human:alice")
    ctx.gw.clients["local"] = fake.FakeClient([fake.bad_json(), fake.bad_json()])
    assert asyncio.run(run_task(ctx, tid)) == "done"
    assert len(own.calls) == 1 and clients["claude"].calls == []  # never the admin's Claude
    assert own.calls[0]["model"] == "gpt-5.1-codex"
    run = conn.execute("SELECT model, cost_usd FROM runs WHERE task_id=? AND attempt=3", (tid,)).fetchone()
    assert run["model"] == "gpt-5.1-codex" and run["cost_usd"] == pytest.approx((100 * 1.25 + 30 * 10) / 1e6)
    assert accounts.spent_today(conn, uid) == pytest.approx(run["cost_usd"])
    assert cost.spent_today(conn) == 0  # alice's spend doesn't eat the admin's daily cap


def test_guest_daily_cap(setup, monkeypatch):
    conn, cfg = setup
    uid = alice(conn).id
    save_acc(conn, uid, daily_usd=0.0001)  # one call (~$0.02) would cross it
    own = fake.FakeClient([fake.finish("x")])
    monkeypatch.setattr(accounts, "client", lambda *a: own)
    ctx, _ = make_ctx(conn, cfg, local=["bad_json", "bad_json"])
    tid = tasks.create(conn, "pricey", owner_id=uid, tags=["claude_ok"], actor="human:alice")
    assert asyncio.run(run_task(ctx, tid)) == "held_for_claude"
    assert "your daily cap" in tasks.get(conn, tid)["result"] and own.calls == []


def test_account_api(setup, monkeypatch):
    conn, _ = setup
    a = client(conn, "alice")
    me = a.get("/api/account").json()
    assert {k: me[k] for k in ("name", "admin", "two_factor", "model", "spent_today")} == {
        "name": "alice", "admin": False, "two_factor": False, "model": None, "spent_today": 0}
    assert me["claude_prices"]["claude-opus-5-5"]["in_per_mtok"] > 0
    t = a.post("/api/chat", json={"text": "help"}).json()["task_id"]
    tasks.set_status(conn, t, "held_for_claude", "no model account yet")
    assert a.post(f"/api/tasks/{t}/allow-claude").status_code == 403
    body = {"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key": KEY, "in_per_mtok": 2,
            "out_per_mtok": 10, "daily_usd": 3}
    r = a.post("/api/account/model", json=body)
    assert r.status_code == 200 and KEY not in r.text and r.json()["key_hint"] == "…cdef"
    assert a.post("/api/account/model", json={**body, "base_url": "x", "provider": "openai"}).status_code == 400
    assert a.get("/api/status").json()["user"]["own_model"] is True
    assert a.get("/api/chat").json()["tasks"][t]["can_allow_claude"] is True
    assert a.post(f"/api/tasks/{t}/allow-claude").json() == {"allowed": True, "requeued": t}

    async def fake_verify(conn_, acc, cfg_):
        return {"ok": True, "models": [acc.model], "error": None}
    monkeypatch.setattr(accounts, "verify", fake_verify)
    assert a.post("/api/account/model/verify").json()["ok"] is True
    assert a.post("/api/account/model/delete").json() == {"removed": True}
    assert a.get("/api/account").json()["model"] is None


def test_two_factor(setup):
    conn, _ = setup
    a = client(conn, "alice")
    s = a.post("/api/account/2fa/begin").json()
    assert s["uri"].startswith("otpauth://totp/Tandem:alice?secret=") and len(s["secret"]) == 32
    assert a.post("/api/account/2fa/confirm", json={"code": "000000"}).status_code == 400
    now_step = int(time.time() // 30)
    assert a.post("/api/account/2fa/confirm", json={"code": auth.totp(s["secret"], now_step)}).json() == {"two_factor": True}
    assert a.post("/api/account/2fa/begin").status_code == 409

    c = TestClient(create_app(conn))
    r = c.post("/api/auth/login", json={"username": "alice", "password": PW})
    assert r.status_code == 401 and r.json()["need_code"] is True and "set-cookie" not in r.headers
    assert c.post("/api/auth/login", json={"username": "alice", "password": PW, "code": "123456"}).status_code == 401
    reused = auth.totp(s["secret"], now_step)  # the code used to confirm can't sign in again
    assert c.post("/api/auth/login", json={"username": "alice", "password": PW, "code": reused}).status_code == 401
    nxt = auth.totp(s["secret"], now_step + 1)
    r = c.post("/api/auth/login", json={"username": "alice", "password": PW, "code": nxt})
    assert r.status_code == 200
    assert a.post("/api/account/2fa/off", json={"password": "wrong"}).status_code == 403
    assert a.post("/api/account/2fa/off", json={"password": PW}).json() == {"two_factor": False}
    assert TestClient(create_app(conn)).post("/api/auth/login", json={"username": "alice", "password": PW}).status_code == 200


def test_password_change(setup):
    conn, _ = setup
    a, other = client(conn, "alice"), client(conn, "alice")
    assert a.post("/api/account/password", json={"old": "nope", "new": "brand new password"}).status_code == 403
    assert a.post("/api/account/password", json={"old": PW, "new": "short"}).status_code == 400
    r = a.post("/api/account/password", json={"old": PW, "new": "brand new password"})
    assert r.status_code == 200
    a.headers["X-Tandem-Token"] = r.json()["csrf"]
    assert a.get("/api/account").status_code == 200  # this browser stays signed in
    assert other.get("/api/account").status_code == 401  # every other session ended


def test_user_admin(setup):
    conn, _ = setup
    adm, a = client(conn, "admin"), client(conn, "alice")
    assert a.get("/api/users").status_code == 403
    assert {u["username"] for u in adm.get("/api/users").json()} == {"admin", "alice"}
    assert adm.post("/api/users", json={"username": "bob", "password": "short"}).status_code == 400
    users = adm.post("/api/users", json={"username": "bob", "password": PW}).json()
    assert any(u["username"] == "bob" and not u["is_admin"] for u in users)
    assert adm.post("/api/users/admin/disable").status_code == 400  # not yourself
    adm.post("/api/users/alice/disable")
    assert a.get("/api/account").status_code == 401
    adm.post("/api/users/alice/enable")
    adm.post("/api/users/alice/password", json={"password": "reset by admin 1"})
    c = TestClient(create_app(conn))
    assert c.post("/api/auth/login", json={"username": "alice", "password": "reset by admin 1"}).status_code == 200
    aid = conn.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    auth.totp_begin(conn, auth.User(aid, "alice", False))
    conn.execute("UPDATE users SET totp_on=1 WHERE username='alice'")
    adm.post("/api/users/alice/2fa-off")
    assert not auth.totp_required(conn, aid)
    assert adm.post("/api/users/alice/explode").status_code == 404


def test_accounts_are_public_mode_only(tmp_path):
    from tandem.web.app import token
    config.save(make_cfg(tmp_path, {}))
    c = TestClient(create_app(db.connect(embed_dim=4)))
    c.headers["X-Tandem-Token"] = token()
    assert c.get("/api/account").status_code == 404 and c.get("/api/users").status_code == 404


def test_guest_api_address_cannot_reach_this_network(setup, monkeypatch):
    import socket
    conn, _ = setup
    uid = alice(conn).id
    real = socket.getaddrinfo

    def fake_dns(host, port, *a, **k):
        table = {"api.openai.com": "104.18.7.192", "intranet.example": "10.0.0.5", "rebind.example": "127.0.0.1"}
        if host in table:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))]
        return real(host, port, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns)
    for url in ("https://intranet.example/v1", "https://127.0.0.1:8080/v1", "https://[::1]/v1", "https://rebind.example/v1",
                "https://169.254.169.254/latest"):
        with pytest.raises(ValueError):
            save_acc(conn, uid, base_url=url)
    acc = save_acc(conn, uid, base_url="https://api.openai.com/v1")
    table_now = {"api.openai.com": "127.0.0.1"}  # DNS changed after saving
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                                                                     (table_now.get(h, "8.8.8.8"), p))])
    with pytest.raises(ValueError):
        accounts.client(conn, acc, make_cfg(__import__("pathlib").Path("."), {}))
