"""FastAPI app: onboarding + dashboard API and static pages. Binds 127.0.0.1 only.

Every state-changing request needs the per-install token in X-Tandem-Token. Browsers can't add that
header cross-origin without a CORS preflight we never answer, so other websites can't drive the API.
The Host check blocks DNS-rebinding. Reads need the token too (header, or the cookie a one-time /open link sets),
so other programs that can reach 127.0.0.1 (containers on the host network, other accounts on this computer)
can't read your chats or take the token out of a page.
"""
from __future__ import annotations

import asyncio
import contextvars
import html
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import audit, auth, care, permissions, config as config_mod
from ..config import AutonomyRule, Price, home
from ..db import now
from ..system import detect as detect_mod
from ..system import probe as probe_mod
from ..system import updater

from .. import resources
STATIC = resources.path("web", "static")
MODEL_NAME = re.compile(r"^[\w.\-:/]{1,128}$")


_actor = contextvars.ContextVar("actor", default="human:ui")


def actor() -> str:
    """Who the audit log names for this request: the signed-in account in public mode, else the local owner."""
    return _actor.get()


def token() -> str:
    p = home() / "token"
    if p.exists() and len(p.read_text().strip()) >= 16:
        return p.read_text().strip()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"token.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_urlsafe(24))
    os.replace(tmp, p)  # an empty or half-written token would disable the write check
    return p.read_text().strip()


class LocalIn(BaseModel):
    provider: str = "ollama"
    base_url: str
    model: str
    embed_model: str = ""
    embed_base_url: str = ""
    embed_dim: int | None = None
    managed: bool = False
    gguf: str = ""
    embed_gguf: str = ""


class ScopeIn(BaseModel):
    path: str
    level: str = "L0"


class ClaudeIn(BaseModel):
    enabled: bool = False
    auth: str = "api_key"
    gcp_project: str = ""
    gcp_workspace_id: str = ""
    gcp_region: str = "global"
    confirm_real_request: bool = False


class SetupIn(BaseModel):
    local: LocalIn
    claude_enabled: bool = False  # kept for older clients; `claude` wins when present
    claude: ClaudeIn | None = None
    daily_usd: float = 2.0
    per_task_usd: float = 0.5
    scopes: list[ScopeIn] = []
    harness: str = "builtin"
    harness_shell: bool = False


class ProbeIn(BaseModel):
    base_url: str
    model: str
    embed_model: str = ""


class PullIn(BaseModel):
    model: str


class DecideIn(BaseModel):
    approve: bool
    note: str = ""


class TaskIn(BaseModel):
    spec: str
    scope: str | None = None
    tags: list[str] = []
    verify: str | None = None
    pin_local: bool = False
    team: bool = False
    criteria: list[str] = []


class NameIn(BaseModel):
    name: str
    embed: str = ""

class LoginIn(BaseModel):
    kind: str  # account | google

class SignInIn(BaseModel):
    username: str
    password: str
    code: str = ""

class PasswordIn(BaseModel):
    old: str = ""
    new: str

class CodeIn(BaseModel):
    code: str = ""
    password: str = ""

class ModelAccountIn(BaseModel):
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""
    in_per_mtok: float
    out_per_mtok: float
    daily_usd: float

class NewUserIn(BaseModel):
    username: str
    password: str
    admin: bool = False

class ChatIn(BaseModel):
    text: str
    space: str | None = None
    scope: str | None = None
    pin_local: bool = False
    team: bool = False
    review: bool = False
    thread_id: str | None = None  # omitted: your most recent chat (or a new one if you have none)
    new_thread: bool = False  # start a new chat with this message
    criteria: list[str] = []  # "done when" lines

class ApplyIn(BaseModel):
    force: bool = False  # apply even though a "done when" command failed


class CardIn(BaseModel):
    """A chat command whose result is a card: /today, /stocks, /analyze, /compare, /watchlist, /journal."""
    command: str
    args: str = ""
    thread_id: str | None = None
    space: str | None = None
    new_thread: bool = False  # a card typed into an empty, new chat starts its own conversation

class ThreadIn(BaseModel):
    title: str | None = None
    archived: bool | None = None
    space: str | None = None

class NewThreadIn(BaseModel):
    title: str = "New chat"
    space: str | None = None

class PlaybookIn(BaseModel):
    name: str
    text: str
    space: str | None = None
    scope: str | None = None
    criteria: list[str] = []

class PlaybookUpdate(BaseModel):
    name: str | None = None
    text: str | None = None
    enabled: bool | None = None
    criteria: list[str] | None = None
    scope: str | None = None
    space: str | None = None

class ProfileIn(BaseModel):
    section: str
    text: str = ""

class ShareIn(BaseModel):
    enabled: bool

class UseModelIn(BaseModel):
    name: str

class MemIn(BaseModel):
    content: str
    space: str | None = None
    procedural: bool = False
    private: bool = False

class SpaceIn(BaseModel):
    name: str
    description: str = ""
    scope: str | None = None
    alert_events: list[str] = []
    accounts: list[str] = []
    kind: str | None = None
    tint: str | None = None

class SpaceUpdate(BaseModel):
    description: str | None = None
    alert_events: list[str] | None = None
    accounts: list[str] | None = None
    kind: str | None = None
    tint: str | None = None

class AgentIn(BaseModel):
    template: str = ""
    name: str = ""
    instructions: str = ""
    tools: list[str] | None = None
    schedule: str | None = None
    pin_local: bool | None = None
    notify: bool = True

class AgentUpdate(BaseModel):
    instructions: str | None = None
    tools: list[str] | None = None
    schedule: str | None = None
    enabled: bool | None = None
    pin_local: bool | None = None
    notify: bool | None = None

class SymbolIn(BaseModel):
    symbol: str
    remove: bool = False

class AlertIn(BaseModel):
    symbol: str
    op: str
    price: float

class EnableIn(BaseModel):
    enabled: bool

class SecretIn(BaseModel):
    name: str
    value: str = ""

class FolderIn(BaseModel):
    path: str
    level: str = "L0"
    remove: bool = False


class SettingsIn(BaseModel):
    daily_usd: float | None = None
    per_task_usd: float | None = None
    harness: str | None = None
    claude_enabled: bool | None = None
    claude_auth: str | None = None
    claude_backend: str | None = None
    claude_ask_first: bool | None = None
    claude_timeout_s: float | None = None
    claude_max_daily_runs: int | None = None
    claude_max_runs_per_task: int | None = None
    proactive: bool | None = None
    keep_awake: bool | None = None
    desktop: bool | None = None
    quiet_hours: str | None = None  # "22:00-08:00", or "" for none
    updates: str | None = None  # auto | ask | off
    update_channel: str | None = None  # stable | beta


class UpdateIn(BaseModel):
    when: str  # now | tonight | later (forget the plan) | skip (this version)


def build_config(cur: config_mod.Config, s: SetupIn) -> config_mod.Config:
    cfg = cur.model_copy(deep=True)
    if not MODEL_NAME.match(s.local.model):
        raise HTTPException(400, "model name has unexpected characters")
    L = cfg.local
    L.provider, L.base_url, L.model, L.embed_model = s.local.provider, s.local.base_url, s.local.model, s.local.embed_model
    L.embed_base_url, L.managed, L.gguf, L.embed_gguf = s.local.embed_base_url, s.local.managed, s.local.gguf, s.local.embed_gguf
    if s.local.embed_dim:
        L.embed_dim = s.local.embed_dim
    c = s.claude or ClaudeIn(enabled=s.claude_enabled)
    if c.auth not in ("api_key", "account", "google_cloud", "vertex"):
        raise HTTPException(400, f"unknown Claude sign-in method {c.auth}")
    cfg.claude.auth, cfg.claude.gcp_project = c.auth, c.gcp_project.strip()
    cfg.claude.gcp_workspace_id, cfg.claude.gcp_region = c.gcp_workspace_id.strip(), c.gcp_region.strip() or "global"
    if c.enabled:
        cat = yaml.safe_load(detect_mod.CATALOG.read_text())["claude"]
        cfg.claude.planner = cfg.claude.planner or cat["planner"]
        cfg.claude.reviewer = cfg.claude.reviewer or cat["reviewer"]
        cfg.claude.worker = cfg.claude.worker or cat["worker"]
        for name, p in cat["prices"].items():
            cfg.claude.prices.setdefault(name, Price(**p))
    else:
        cfg.claude.planner = cfg.claude.reviewer = cfg.claude.worker = ""
    if not (0 <= s.per_task_usd <= s.daily_usd <= 1000):
        raise HTTPException(400, "caps must satisfy 0 <= per-task <= daily <= 1000")
    cfg.budget.daily_usd, cfg.budget.per_task_usd = s.daily_usd, s.per_task_usd
    if s.harness not in ("builtin", "pi", "opencode"):
        raise HTTPException(400, f"unknown harness {s.harness}")
    cfg.harness.local, cfg.harness.shell = s.harness, s.harness_shell
    cfg.autonomy = [folder_rule(sc.path, sc.level) for sc in s.scopes]
    return cfg


def folder_rule(path: str, level: str) -> AutonomyRule:
    p = Path(path).expanduser()
    if level not in ("L0", "L1"):
        raise HTTPException(400, f"autonomy level must be L0 or L1 (L2 is never granted): {level}")
    if not p.is_dir():
        raise HTTPException(400, f"not a folder: {path}")
    r = p.resolve()
    if r == Path(r.anchor) or r == Path.home().resolve():  # / on Linux, any drive root (C:\) on Windows
        raise HTTPException(400, "share a project folder, not a whole drive or your whole home folder")
    return AutonomyRule(path=str(p.resolve()), level=level)


def save_profile(conn, detected: dict | None = None, probe: dict | None = None) -> None:
    r = conn.execute("SELECT detected, probes FROM system_profile WHERE id=1").fetchone()
    det = json.loads(r[0]) if r else {}
    probes = json.loads(r[1]) if r else {}
    if detected is not None:
        det = detected
    if probe is not None:
        probes[probe["model"]] = probe
    conn.execute("INSERT INTO system_profile (id, detected, probes, updated_at) VALUES (1,?,?,?)"
                 " ON CONFLICT(id) DO UPDATE SET detected=excluded.detected, probes=excluded.probes,"
                 " updated_at=excluded.updated_at", (json.dumps(det), json.dumps(probes), now()))


# Public mode: paths only admins may use (machine setup, money, accounts, the shared paper desk, oversight).
ADMIN_ONLY = ("/onboarding", "/dashboard", "/api/onboarding", "/api/jobs", "/api/llama", "/api/claude", "/api/harness",
              "/api/models", "/api/settings", "/api/notify", "/api/connectors", "/api/stocks", "/api/audit",
              "/api/proposals", "/api/kill/release", "/api/users", "/api/quit", "/api/update", "/api/care")
OPEN = {("GET", "/login"), ("POST", "/api/auth/login"), ("POST", "/api/auth/signup"), ("GET", "/api/auth/me")}
COOKIE = "tandem_session"
LOCAL_COOKIE = "tandem_local"
LOCKED = ("<!doctype html><meta charset=utf-8><title>Tandem</title><body style=\"font:16px system-ui;max-width:34em;"
          "margin:15vh auto;padding:0 1em;background:#0e0e0f;color:#e8e8ea\"><h1>Tandem is running</h1>"
          "<p>Open it from your app menu, or run <code>tandem app</code>. To use a browser instead, run "
          "<code>tandem app --link</code> and open the link it prints. It works once, so other programs on "
          "this computer can't read your workspace.</p>")
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def admin_only(method: str, path: str) -> bool:
    return path.startswith(ADMIN_ONLY)


def create_app(conn, daemon=None, port: int = 7777) -> FastAPI:
    app = FastAPI(title="Tandem", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(config_mod.Problem)
    async def problem(request: Request, e: config_mod.Problem):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": str(e)}, status_code=503)
        return HTMLResponse(LOCKED.replace("<h1>Tandem is running</h1>", "<h1>Tandem needs a fix</h1>")
                            .split("<p>")[0] + f"<p>{html.escape(str(e))}</p>", status_code=503)
    app.state.conn, app.state.daemon = conn, daemon
    tok = token()
    pub = config_mod.load().public  # read once: switching modes needs a restart
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost", "testserver"}
    if pub.enabled:
        allowed_hosts |= {h for name in pub.hosts for h in (name, f"{name}:{port}", f"{name}:443")}
    links: dict[str, float] = {}  # one-time /open codes -> expiry
    limiter = auth.Limiter()  # per username + address: 5 failures per 15 minutes
    ip_limiter = auth.Limiter(n=20)  # per address, across usernames: stops sweeps, spares a shared household IP

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path, method = request.url.path, request.method
        hook = path.startswith("/hooks/")  # authenticated by their own per-hook token
        if not hook and request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"error": "bad host"}, status_code=403)
        writes = method not in ("GET", "HEAD") and not hook
        if not pub.enabled:
            request.state.user, request.state.csrf = auth.LOCAL, tok
            if not (hook or path.startswith("/static/") or path == "/open"
                    or secrets.compare_digest(request.headers.get("x-tandem-token", ""), tok)
                    or secrets.compare_digest(request.cookies.get(LOCAL_COOKIE, ""), tok)):
                if path.startswith("/api/"):
                    return JSONResponse({"error": "open Tandem from its app, or run `tandem app --link`"},
                                        status_code=401)
                return HTMLResponse(LOCKED, status_code=401, headers={"Cache-Control": "no-store"})
            if writes and not secrets.compare_digest(request.headers.get("x-tandem-token", ""), tok):
                return JSONResponse({"error": "missing or bad X-Tandem-Token"}, status_code=403)
        else:
            sess = auth.session(conn, request.cookies.get(COOKIE))
            request.state.user, request.state.csrf = sess if sess else (None, "")
            if sess:
                _actor.set(f"human:{sess[0].name}")
            if not sess and not (hook or path.startswith("/static/") or (method, path) in OPEN):
                if path.startswith("/api/"):
                    return JSONResponse({"error": "sign in first"}, status_code=401)
                return RedirectResponse("/login", status_code=303)
            if writes and (method, path) not in OPEN:
                if not secrets.compare_digest(request.headers.get("x-tandem-token", ""), request.state.csrf or "-"):
                    return JSONResponse({"error": "missing or bad X-Tandem-Token"}, status_code=403)
            if sess and not sess[0].admin and admin_only(method, path):
                return JSONResponse({"error": "only an admin can do that"}, status_code=403)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        if pub.enabled:
            resp.headers["Content-Security-Policy"] = CSP
            if path.startswith("/api/"):
                resp.headers["Cache-Control"] = "no-store"
        return resp

    def page(name: str, request: Request) -> HTMLResponse:
        html = (STATIC / name).read_text().replace("{{TOKEN}}", request.state.csrf)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    def me(request: Request) -> auth.User:
        return request.state.user

    @app.post("/api/local/link")
    def local_link():
        """A one-time link that signs this browser in (the token itself never goes on a command line)."""
        if pub.enabled:
            raise HTTPException(404)
        for c in [c for c, t in links.items() if t < time.monotonic()]:
            links.pop(c, None)
        code = secrets.token_urlsafe(24)
        links[code] = time.monotonic() + 120
        return {"path": f"/open?code={code}"}

    @app.get("/open")
    def open_link(code: str = "", next: str = "/"):
        if pub.enabled:
            return RedirectResponse("/login")
        expiry = links.pop(code, None)
        if expiry is None or expiry < time.monotonic():
            return HTMLResponse(LOCKED.replace("<h1>Tandem is running</h1>", "<h1>That link has expired</h1>"),
                                status_code=401, headers={"Cache-Control": "no-store"})
        resp = RedirectResponse(next if next.startswith("/") and not next.startswith("//") else "/", status_code=303)
        resp.set_cookie(LOCAL_COOKIE, tok, httponly=True, samesite="strict", path="/", max_age=400 * 86400)
        return resp

    @app.get("/")
    def root(request: Request):
        if not config_mod.load().configured and me(request).admin:
            return RedirectResponse("/onboarding")
        return RedirectResponse("/app")

    @app.get("/app")
    def app_page(request: Request):
        if not config_mod.load().configured and me(request).admin:
            return RedirectResponse("/onboarding")
        return page("app.html", request)

    @app.get("/onboarding")
    def onboarding(request: Request):
        return page("onboarding.html", request)

    # ---------- accounts (public mode) ----------

    @app.get("/login")
    def login_page(request: Request):
        if not pub.enabled or me(request):
            return RedirectResponse("/app")
        return HTMLResponse((STATIC / "login.html").read_text().replace("{{SIGNUP}}", "1" if pub.allow_signup else ""),
                            headers={"Cache-Control": "no-store"})

    def _signed_in(user: auth.User, request: Request) -> JSONResponse:
        tok_, csrf = auth.create_session(conn, user, pub.session_days)
        r = JSONResponse({"user": user.name, "admin": user.admin, "csrf": csrf})
        r.set_cookie(COOKIE, tok_, max_age=int(pub.session_days * 86400), httponly=True, samesite="strict",
                     secure=pub.secure_cookies, path="/")
        return r

    def _json_only(request: Request) -> None:
        # a cross-site HTML form can't send application/json without a CORS preflight we never answer
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "send JSON")

    @app.post("/api/auth/login")
    async def sign_in(b: SignInIn, request: Request):
        if not pub.enabled:
            raise HTTPException(404, "accounts are off (single-user install)")
        _json_only(request)
        ip = request.client.host if request.client else "?"
        key = f"{ip}|{b.username.lower()}"
        if limiter.blocked(key) or ip_limiter.blocked(ip):
            raise HTTPException(429, "too many attempts; wait 15 minutes")
        user = await asyncio.to_thread(auth.authenticate, conn, b.username, b.password)
        if not user:
            limiter.fail(key)
            ip_limiter.fail(ip)
            audit.log(conn, "anonymous", "sign_in_failed", {"username": b.username[:40]})
            raise HTTPException(401, "wrong username or password")
        if auth.totp_required(conn, user.id):
            if not b.code:
                return JSONResponse({"detail": "enter the 6-digit code from your authenticator app",
                                     "need_code": True}, status_code=401)
            if not auth.totp_verify(conn, user.id, b.code):
                limiter.fail(key)
                ip_limiter.fail(ip)
                audit.log(conn, "anonymous", "sign_in_failed", {"username": b.username[:40], "step": "code"})
                return JSONResponse({"detail": "that code didn't match; try the next one", "need_code": True},
                                    status_code=401)
        limiter.ok(key)
        return _signed_in(user, request)

    @app.post("/api/auth/signup")
    async def sign_up(b: SignInIn, request: Request):
        if not (pub.enabled and pub.allow_signup):
            raise HTTPException(403, "sign-ups are off; ask an admin for an account")
        _json_only(request)
        host = request.client.host if request.client else "?"
        if limiter.blocked(f"signup|{host}"):
            raise HTTPException(429, "too many sign-ups from here; try later")
        limiter.fail(f"signup|{host}")  # counts every sign-up, not only failures
        try:
            uid = await asyncio.to_thread(auth.create_user, conn, b.username, b.password, admin=False,
                                          actor="anonymous:signup")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _signed_in(auth.User(uid, b.username, False), request)

    @app.post("/api/auth/logout")
    def sign_out(request: Request):
        auth.end_session(conn, request.cookies.get(COOKIE))
        r = JSONResponse({"signed_out": True})
        r.delete_cookie(COOKIE, path="/")
        return r

    # ---------- your account (public mode) and user management (admins) ----------

    from ..models import accounts as accounts_mod

    def _public_only():
        if not pub.enabled:
            raise HTTPException(404, "accounts are off (single-user install)")

    @app.get("/api/account")
    def account(request: Request):
        _public_only()
        u = me(request)
        acc = accounts_mod.get(conn, u.id)
        return {"name": u.name, "admin": u.admin, "two_factor": auth.totp_required(conn, u.id),
                "model": acc.view() if acc else None,
                "spent_today": round(accounts_mod.spent_today(conn, u.id), 4) if acc else 0,
                "claude_prices": yaml.safe_load(detect_mod.CATALOG.read_text())["claude"]["prices"]}

    @app.post("/api/account/password")
    async def account_password(b: PasswordIn, request: Request):
        _public_only()
        try:
            await asyncio.to_thread(auth.change_password, conn, me(request), b.old, b.new)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _signed_in(me(request), request)  # every old session ended; this browser stays signed in

    @app.post("/api/account/2fa/begin")
    def account_2fa_begin(request: Request):
        _public_only()
        if auth.totp_required(conn, me(request).id):
            raise HTTPException(409, "two-factor sign-in is already on")
        return auth.totp_begin(conn, me(request))

    @app.post("/api/account/2fa/confirm")
    def account_2fa_confirm(b: CodeIn, request: Request):
        _public_only()
        if not auth.totp_confirm(conn, me(request), b.code):
            raise HTTPException(400, "that code didn't match; check the time on your phone and try again")
        return {"two_factor": True}

    @app.post("/api/account/2fa/off")
    async def account_2fa_off(b: CodeIn, request: Request):
        _public_only()
        u = me(request)
        r = conn.execute("SELECT pw_hash FROM users WHERE id=?", (u.id,)).fetchone()
        if not await asyncio.to_thread(auth.verify_password, b.password, r["pw_hash"]):
            raise HTTPException(403, "your password is wrong")
        auth.totp_off(conn, u.id, f"human:{u.name}")
        return {"two_factor": False}

    @app.post("/api/account/model")
    def account_model(b: ModelAccountIn, request: Request):
        _public_only()
        u = me(request)
        try:
            return accounts_mod.save(conn, u.id, actor=f"human:{u.name}", **b.model_dump()).view()
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/account/model/delete")
    def account_model_delete(request: Request):
        _public_only()
        u = me(request)
        accounts_mod.remove(conn, u.id, f"human:{u.name}")
        return {"removed": True}

    @app.post("/api/account/model/verify")
    async def account_model_verify(request: Request):
        _public_only()
        acc = accounts_mod.get(conn, me(request).id)
        if not acc:
            raise HTTPException(404, "no model account saved")
        return await accounts_mod.verify(conn, acc, config_mod.load())

    @app.get("/api/users")
    def users_list():
        _public_only()
        rows_ = auth.list_users(conn)
        on = {r[0] for r in conn.execute("SELECT id FROM users WHERE totp_on=1")}
        own = {r[0] for r in conn.execute("SELECT user_id FROM user_models")}
        return [{**u, "two_factor": u["id"] in on, "own_model": u["id"] in own} for u in rows_]

    @app.post("/api/users")
    async def users_add(b: NewUserIn, request: Request):
        _public_only()
        try:
            await asyncio.to_thread(auth.create_user, conn, b.username, b.password, admin=b.admin,
                                    actor=f"human:{me(request).name}")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return users_list()

    @app.post("/api/users/{name}/{action}")
    async def users_action(name: str, action: str, request: Request, b: CodeIn | None = None):
        _public_only()
        u = me(request)
        actor = f"human:{u.name}"
        if name.lower() == u.name.lower() and action == "disable":
            raise HTTPException(400, "you can't disable yourself")
        try:
            if action == "disable":
                auth.disable_user(conn, name, actor)
            elif action == "enable":
                auth.enable_user(conn, name, actor)
            elif action == "password":
                await asyncio.to_thread(auth.set_password, conn, name, (b.password if b else ""), actor)
            elif action == "2fa-off":
                r = conn.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
                if not r:
                    raise ValueError(f"no user {name}")
                auth.totp_off(conn, r["id"], actor)
            else:
                raise HTTPException(404, "unknown action")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return users_list()

    @app.get("/api/auth/me")
    def who(request: Request):
        u = me(request)
        return {"public": pub.enabled, "user": u.name if u else None, "admin": bool(u and u.admin)}

    # ---------- onboarding API ----------

    @app.get("/api/onboarding/state")
    def state():
        cfg = config_mod.load()
        r = conn.execute("SELECT detected, probes FROM system_profile WHERE id=1").fetchone()
        return {"configured": cfg.configured, "config_path": str(config_mod.config_path()),
                "home": str(Path.home()), "local": cfg.local.model_dump(),
                "claude_enabled": bool(cfg.claude.worker), "budget": cfg.budget.model_dump(),
                "claude": {"auth": cfg.claude.auth, "gcp_project": cfg.claude.gcp_project,
                           "gcp_workspace_id": cfg.claude.gcp_workspace_id, "gcp_region": cfg.claude.gcp_region},
                "harness": cfg.harness.local, "harness_shell": cfg.harness.shell,
                "scopes": [a.model_dump() for a in cfg.autonomy],
                "detected": json.loads(r[0]) if r else None, "probes": json.loads(r[1]) if r else {}}

    @app.post("/api/onboarding/detect")
    async def detect(part: str = "all"):
        """part=hardware|runtimes lets the page resolve rows as each probe returns."""
        key_env = config_mod.load().claude.api_key_env
        if part == "hardware":
            return await asyncio.to_thread(detect_mod.hardware, key_env)
        if part == "runtimes":
            return {"runtimes": await detect_mod.runtimes()}
        info = await detect_mod.detect(key_env)
        save_profile(conn, detected=info)
        return info

    @app.post("/api/onboarding/recommend")
    def recommend(info: dict):
        for k in ("memory", "gpus", "runtimes"):
            if k not in info:
                raise HTTPException(400, f"missing {k}")
        info["recommendations"] = detect_mod.recommend(info)
        save_profile(conn, detected=info)
        return info

    @app.post("/api/onboarding/probe")
    async def probe(p: ProbeIn):
        if not MODEL_NAME.match(p.model):
            raise HTTPException(400, "bad model name")
        cfg = config_mod.load()
        key = os.environ.get(cfg.local.api_key_env, "") if cfg.local.api_key_env else ""
        res = await probe_mod.probe(p.base_url, p.model, key)
        if p.embed_model and MODEL_NAME.match(p.embed_model):
            res["embed_model"] = p.embed_model
            res["embed_dim"] = await probe_mod.embed_dim(p.base_url, p.embed_model, key)
        save_profile(conn, probe=res)
        audit.log(conn, actor(), "model_probe", res)
        return res

    @app.post("/api/onboarding/ollama/start")
    async def ollama_start():
        exe = shutil.which("ollama")
        if not exe:
            raise HTTPException(404, "ollama is not installed")
        async with httpx.AsyncClient(timeout=0.5) as c:
            try:
                await c.get("http://127.0.0.1:11434/api/tags")
                return {"running": True, "started": False}
            except httpx.HTTPError:
                pass
            from ..system.procs import spawn_kwargs
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, **spawn_kwargs(detached=True))
            audit.log(conn, actor(), "ollama_started", {})
            for _ in range(40):
                await asyncio.sleep(0.25)
                try:
                    await c.get("http://127.0.0.1:11434/api/tags")
                    return {"running": True, "started": True}
                except httpx.HTTPError:
                    continue
        raise HTTPException(504, "ollama did not start within 10 seconds")

    @app.post("/api/onboarding/ollama/pull")
    async def ollama_pull(p: PullIn):
        if not MODEL_NAME.match(p.model):
            raise HTTPException(400, "bad model name")
        audit.log(conn, actor(), "ollama_pull", {"model": p.model})

        async def stream():
            try:
                async with httpx.AsyncClient(timeout=None) as c:
                    async with c.stream("POST", "http://127.0.0.1:11434/api/pull",
                                        json={"model": p.model, "stream": True}) as r:
                        async for line in r.aiter_lines():
                            if line.strip():
                                yield line + "\n"
            except httpx.HTTPError as e:
                yield json.dumps({"error": f"could not reach Ollama: {e.__class__.__name__}"}) + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.post("/api/onboarding/preview")
    def preview(s: SetupIn):
        return {"yaml": config_mod.dump(build_config(config_mod.load(), s)),
                "path": str(config_mod.config_path())}

    @app.post("/api/onboarding/save")
    def save(s: SetupIn):
        cfg = build_config(config_mod.load(), s)
        path = config_mod.save(cfg)
        if cfg.local.managed:  # keep the managed servers in step with the config
            jobs_mod.start("llama-start", cfg.local.model, lambda j: llamacpp.ensure_running(cfg, j))
        if app.state.daemon:
            app.state.daemon.reload()
        audit.log(conn, actor(), "config_written", {"path": str(path), "local_model": cfg.local.model,
                                                       "claude": bool(cfg.claude.worker),
                                                       "scopes": [a.model_dump() for a in cfg.autonomy]})
        return {"saved": str(path)}

    # ---------- jobs, managed llama.cpp, Claude sign-in, harnesses ----------

    from ..system import jobs as jobs_mod, llamacpp, claude_auth
    from .. import connectors as connectors_mod, notify as notify_mod, spaces as spaces_mod, threads as threads_mod
    from ..agent import harness as harness_mod

    def _claude_status(cfg):
        if cfg.claude.backend == "claude_code":
            from ..models.claude_code import status
            return status(cfg.claude)
        return claude_auth.status(cfg)

    def _job(kind, title, fn):
        return jobs_mod.start(kind, title, fn).view()

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        j = jobs_mod.JOBS.get(jid)
        if not j:
            raise HTTPException(404, "no such job")
        return j.view()

    @app.post("/api/jobs/{jid}/cancel")
    def job_cancel(jid: str):
        j = jobs_mod.JOBS.get(jid)
        if j:
            j.cancelled = True
        return {"cancelled": bool(j)}

    def _entry(name: str) -> dict:
        cat = llamacpp.catalog()
        for e in cat["chat"] + cat["embed"]:
            if e["name"] == name:
                return e
        raise HTTPException(404, f"{name} is not in the catalog")

    @app.get("/api/llama/status")
    def llama_status():
        b = llamacpp.server_binary()
        try:
            build = llamacpp.pick_build()
        except RuntimeError as e:
            build = {"variant": None, "why": str(e), "assets": []}
        return {"installed": bool(b), "binary": str(b) if b else None, "build": build,
                "models": llamacpp.installed_models(), "running": {p: bool(llamacpp.running_pid(p)) for p in (8080, 8081)}}

    @app.post("/api/llama/install")
    def llama_install():
        audit.log(conn, actor(), "llamacpp_install", {})
        return _job("llama-install", "llama.cpp", lambda j: llamacpp.install(j))


    @app.post("/api/llama/download")
    def llama_download(b: NameIn):
        e = _entry(b.name)
        audit.log(conn, actor(), "model_download", {"repo": e["repo"], "file": e["file"]})
        return _job("download", e["name"], lambda j: llamacpp.download_model(e, j))

    @app.post("/api/llama/start")
    def llama_start(b: NameIn):
        chat = _entry(b.name)
        emb = _entry(b.embed) if b.embed else None
        tmp = config_mod.Config(local=config_mod.LocalCfg(
            provider="llamacpp", managed=True, model=chat["name"], gguf=chat["name"],
            embed_model=emb["name"] if emb else "", embed_gguf=emb["name"] if emb else ""))

        def run(j):
            llamacpp.stop_all(tmp)
            llamacpp.ensure_running(tmp, j)
            return {"base_url": f"http://127.0.0.1:{tmp.local.port}/v1", "model": chat["name"],
                    "embed_base_url": f"http://127.0.0.1:{tmp.local.embed_port}/v1" if emb else "",
                    "embed_model": emb["name"] if emb else "", "embed_dim": emb["dim"] if emb else None}
        audit.log(conn, actor(), "llamacpp_start", {"model": chat["name"]})
        return _job("llama-start", chat["name"], run)

    @app.post("/api/llama/stop")
    def llama_stop():
        for port in (8080, 8081):
            llamacpp.stop(port)
        return {"stopped": True}


    @app.get("/api/claude/status")
    def claude_status():
        return _claude_status(config_mod.load())

    @app.post("/api/claude/login")
    def claude_login(b: LoginIn):
        if config_mod.load().claude.backend == "claude_code":
            raise HTTPException(400, "Tandem does not manage Claude Code sign-in; use the official `claude` CLI")
        if b.kind not in ("account", "google"):
            raise HTTPException(400, "kind must be account or google")
        audit.log(conn, actor(), "claude_login_started", {"kind": b.kind})
        return _job("claude-login", b.kind, lambda j: claude_auth.login(b.kind, j))

    @app.post("/api/claude/verify")
    async def claude_verify(c: ClaudeIn):
        cfg = config_mod.load()
        if cfg.claude.backend == "claude_code":
            if not c.confirm_real_request:
                raise HTTPException(400, "confirm this real Claude Code request before continuing")
            from ..models.claude_code import verify_cli
            return await verify_cli(cfg, conn, actor())
        cfg.claude.auth, cfg.claude.gcp_project = c.auth, c.gcp_project
        cfg.claude.gcp_workspace_id, cfg.claude.gcp_region = c.gcp_workspace_id, c.gcp_region or "global"
        why = claude_auth.unavailable(cfg)
        if why:
            return {"ok": False, "error": why}
        return await claude_auth.verify(cfg)

    @app.get("/api/harness")
    def harness_status():
        return harness_mod.available(config_mod.load())

    @app.post("/api/harness/build-pi")
    def harness_build():
        audit.log(conn, actor(), "harness_build", {"harness": "pi"})
        return _job("build-pi", "pi", lambda j: harness_mod.build_pi_image(config_mod.load(), j))

    # ---------- dashboard ----------

    from .. import approvals as approvals_mod, killswitch, proposals as proposals_mod, sandbox as sandbox_mod, tasks
    from ..models import cost
    from ..teams import board as board_fn

    @app.get("/dashboard")
    def dashboard():
        return RedirectResponse("/app#tasks")  # the app maps old hashes: #tasks opens Activity

    # ---------- the app: chat, models, memory, settings ----------


    def _task_view(tid: str, admin: bool = True) -> dict:
        t = tasks.get(conn, tid)
        if not t:
            return {}
        run = conn.execute("SELECT provider, model, attempt, steps, status, fail_signal, fail_detail, diff, role, started_at"
                           " FROM runs WHERE task_id=? ORDER BY started_at DESC LIMIT 1", (tid,)).fetchone()
        done = conn.execute("SELECT diff FROM runs WHERE task_id=? AND status='succeeded' AND diff IS NOT NULL"
                            " AND diff != '' ORDER BY started_at DESC LIMIT 1", (tid,)).fetchone()
        files = [l[6:] for l in (done["diff"] if done else "").splitlines() if l.startswith("+++ b/")]
        prior = conn.execute("SELECT fail_signal FROM runs WHERE task_id=? AND fail_signal IS NOT NULL"
                             " ORDER BY started_at", (tid,)).fetchall()
        kids = conn.execute("SELECT status, COUNT(*) n FROM tasks WHERE parent_id=? GROUP BY status", (tid,)).fetchall()
        applied = conn.execute("SELECT 1 FROM audit_log WHERE task_id=? AND event='diff_applied' LIMIT 1", (tid,)).fetchone()
        apps = [dict(a) for a in conn.execute("SELECT id, tool, args, tainted, rationale FROM approvals a WHERE status='pending'"
                                              " AND run_id IN (SELECT id FROM runs WHERE task_id=?)", (tid,))]
        cfg = app.state.daemon.cfg if app.state.daemon else config_mod.load()
        asks = (admin and t["status"] == "held_for_claude" and not t["pin_local"]
                and (cfg.claude.ask_first or cfg.claude.backend == "claude_code")
                and "claude_ok" not in t["tags"])
        from .. import criteria as criteria_mod
        crit = criteria_mod.load(t)
        last = conn.execute("SELECT diff FROM runs WHERE task_id=? AND diff IS NOT NULL AND diff != '' AND"
                            " sandbox_ref IS NOT NULL ORDER BY started_at DESC LIMIT 1", (tid,)).fetchone()
        draft = [] if files else [l[6:] for l in (last["diff"] if last else "").splitlines() if l.startswith("+++ b/")]
        discarded = conn.execute("SELECT 1 FROM audit_log WHERE task_id=? AND event='sandbox_discarded' LIMIT 1",
                                 (tid,)).fetchone()
        stats = {}
        for l in (done["diff"] if done else (last["diff"] if last else "")).splitlines():
            if l.startswith("+++ b/"):
                cur = l[6:]
                stats[cur] = [0, 0]
            elif l.startswith("+") and not l.startswith("+++") and stats:
                stats[cur][0] += 1
            elif l.startswith("-") and not l.startswith("---") and stats:
                stats[cur][1] += 1
        return {"id": tid, "status": t["status"], "title": t["title"], "result": (t["result"] or "")[:6000],
                "can_allow_claude": asks, "criteria": crit, "draft_files": draft, "file_stats": stats,
                "discarded": bool(discarded), "agent_id": t.get("agent_id"), "space_id": t.get("space_id"),
                "tags": t["tags"], "created_at": t["created_at"],
                "kids": [dict(r) for r in conn.execute("SELECT id, title, status FROM tasks WHERE parent_id=?"
                                                         " ORDER BY created_at", (tid,))] if kids else [],
                "scope_dir": t["scope_dir"], "pin_local": bool(t["pin_local"]),
                "run": dict(run) | {"diff": None} if run else None, "signals": [r[0] for r in prior],
                "files": files, "applied": bool(applied), "approvals": apps,
                "steps": {r["status"]: r["n"] for r in kids}, "updated_at": t["updated_at"]}

    @app.get("/api/chat")
    def chat_list(request: Request, limit: int = 80, thread: str = ""):
        u = me(request)
        w, a = auth.visible(u)
        if thread:
            if not threads_mod.get(conn, u, thread):
                raise HTTPException(404, "no such chat")
            w, a = f"{w} AND thread_id = ?", [*a, thread]
        limit = max(1, min(limit, 2000))
        msgs = [dict(r) for r in conn.execute(f"SELECT * FROM chat WHERE {w} ORDER BY id DESC LIMIT ?",
                                              (*a, limit + 1))][::-1]
        more = len(msgs) > limit
        msgs = msgs[1:] if more else msgs
        for m in msgs:
            if m.get("data"):
                try:
                    m["data"] = json.loads(m["data"])
                except ValueError:
                    m["data"] = None
        esc = _can_escalate(u)
        return {"messages": msgs, "more": more,
                "tasks": {m["task_id"]: _task_view(m["task_id"], esc) for m in msgs if m["task_id"]},
                "proposals": proposals_mod.pending(conn) if u.admin else [], "status": status(request)}

    def _check_scope(u: auth.User, scope: str | None) -> None:
        if scope and not u.admin:
            raise HTTPException(403, "only an admin can point tasks at folders on this machine")
        if scope and not Path(scope).expanduser().is_dir():
            raise HTTPException(400, f"not a folder: {scope}")
        if why := permissions.no_access(config_mod.load(), scope):
            raise HTTPException(400, why)

    @app.post("/api/chat")
    def chat_send(b: ChatIn, request: Request):
        from .. import capture, criteria as criteria_mod
        u = me(request)
        text = b.text.strip()
        if not text:
            raise HTTPException(400, "say something")
        _check_scope(u, b.scope)
        space = spaces_mod.get_space(conn, b.space, u) if b.space else None
        if b.space and not space:
            raise HTTPException(400, "no such space")
        crit = criteria_mod.parse(b.criteria)
        if any(c["kind"] == "command" for c in crit) and not u.admin:
            raise HTTPException(403, "only an admin can add a command to run (it runs on this machine)")
        if b.thread_id and not b.new_thread:
            th = threads_mod.get(conn, u, b.thread_id)
            if not th:
                raise HTTPException(404, "no such chat")
        else:
            th = None if b.new_thread else threads_mod.latest(conn, u)
        if not th:
            th = threads_mod.get(conn, u, threads_mod.create(conn, u, threads_mod.title_from(text),
                                                             space["id"] if space else None))
        elif th["title"] in ("New chat", "") and not conn.execute("SELECT 1 FROM chat WHERE thread_id=?", (th["id"],)).fetchone():
            conn.execute("UPDATE threads SET title=? WHERE id=?", (threads_mod.title_from(text), th["id"]))
        w, a = auth.visible(u, "c.owner_id")
        prev = conn.execute("SELECT c.text, t.result FROM chat c LEFT JOIN tasks t ON c.task_id=t.id"
                            f" WHERE c.role='user' AND c.thread_id = ? AND {w} ORDER BY c.id DESC LIMIT 4",
                            (th["id"], *a)).fetchall()[::-1]
        what = capture.match(text) if space and space.get("kind") == "life" else None
        if what:  # quick capture: no model, one approved write (or a local reminder)
            tid = tasks.create(conn, f"Quick capture: {what}", title=f"Capture: {what}"[:80], source="chat",
                               tags=[capture.TAG], space_id=space["id"], owner_id=u.id, max_level="L2",
                               actor=f"human:{u.name if u.id else 'ui'}")
            cid = conn.execute("INSERT INTO chat (role, text, task_id, owner_id, thread_id, created_at) VALUES"
                               " ('user', ?, ?, ?, ?, ?)", (text, tid, u.id, th["id"], now())).lastrowid
            threads_mod.touch(conn, th["id"])
            if app.state.daemon:
                app.state.daemon.poke()
            return {"id": cid, "task_id": tid, "thread_id": th["id"], "capture": True}
        spec = text
        if prev:  # the user's own earlier words are instructions; earlier *answers* are only data
            spec = ("Earlier in this conversation the user asked:\n" + "\n".join(f"- {p['text'][:300]}" for p in prev)
                    + f"\n\nNow the user asks:\n{text}")
        inputs = [f"answer to the earlier request '{p['text'][:80]}':\n{p['result'][:1500]}" for p in prev if p["result"]]
        tags = (["team"] if b.team else []) + (["review"] if b.review else [])
        tid = tasks.create(conn, spec, title=text.splitlines()[0][:80], source="chat",
                           scope_dir=b.scope or (space["scope_dir"] if space else None), tags=tags,
                           pin_local=b.pin_local, inputs=inputs, space_id=space["id"] if space else None,
                           owner_id=u.id, criteria=crit or None, actor=f"human:{u.name if u.id else 'ui'}")
        cid = conn.execute("INSERT INTO chat (role, text, task_id, owner_id, thread_id, created_at) VALUES"
                           " ('user', ?, ?, ?, ?, ?)", (text, tid, u.id, th["id"], now())).lastrowid
        threads_mod.touch(conn, th["id"])
        if app.state.daemon:
            app.state.daemon.poke()
        return {"id": cid, "task_id": tid, "thread_id": th["id"]}

    # ---------- chats (threads) ----------

    @app.get("/api/threads")
    def threads_list(request: Request, q: str = "", space: str = "", limit: int = 20, archived: bool = False):
        u = me(request)
        sp = spaces_mod.get_space(conn, space, u) if space else None
        if space and not sp:
            raise HTTPException(404, "no such space")
        return {"threads": threads_mod.listing(conn, u, q, sp["id"] if sp else None, limit, archived)}

    @app.post("/api/threads")
    def threads_new(b: NewThreadIn, request: Request):
        u = me(request)
        sp = spaces_mod.get_space(conn, b.space, u) if b.space else None
        if b.space and not sp:
            raise HTTPException(400, "no such space")
        return threads_mod.get(conn, u, threads_mod.create(conn, u, b.title.strip()[:80] or "New chat",
                                                           sp["id"] if sp else None))

    @app.post("/api/threads/{thread_id}")
    def threads_edit(thread_id: str, b: ThreadIn, request: Request):
        u = me(request)
        sp = None
        if b.space:
            sp = spaces_mod.get_space(conn, b.space, u)
            if not sp:
                raise HTTPException(400, "no such space")
        try:
            t = threads_mod.update(conn, u, thread_id, title=b.title, archived=b.archived,
                                   space_id=sp["id"] if sp else None)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not t:
            raise HTTPException(404, "no such chat")
        return t


    @app.post("/api/models/use")
    def models_use(b: UseModelIn):
        """Switch Tandem's managed llama.cpp to a catalog model: download if needed, start, test, save."""
        e = _entry(b.name)
        audit.log(conn, actor(), "model_switch", {"model": e["name"]})

        def run(j):
            import asyncio as aio
            cfg = config_mod.load()
            if not llamacpp.server_binary():
                j.message = "installing llama.cpp"
                llamacpp.install(j)
            if not llamacpp.model_path(e).exists():
                j.message = f"downloading {e['name']}"
                llamacpp.download_model(e, j)
            emb = llamacpp.catalog()["embed"][0]
            if not llamacpp.model_path(emb).exists():
                llamacpp.download_model(emb, j)
            L = cfg.local
            L.provider, L.managed, L.model, L.gguf = "llamacpp", True, e["name"], e["name"]
            L.base_url = f"http://127.0.0.1:{L.port}/v1"
            L.embed_model, L.embed_gguf, L.embed_dim = emb["name"], emb["name"], emb["dim"]
            L.embed_base_url = f"http://127.0.0.1:{L.embed_port}/v1"
            j.total = j.done = 0
            llamacpp.stop_all(cfg)
            llamacpp.ensure_running(cfg, j)
            j.message = "testing with real prompts"
            res = aio.run(probe_mod.probe(L.base_url, L.model))
            save_profile(conn, probe=res)
            if res["error"]:
                raise RuntimeError(res["error"])
            config_mod.save(cfg)
            if app.state.daemon:
                app.state.daemon.reload()
            return {"probe": res}
        return _job("model-switch", e["name"], run)

    @app.get("/api/models")
    async def models_list():
        cfg = config_mod.load()
        r = conn.execute("SELECT detected, probes FROM system_profile WHERE id=1").fetchone()
        info = json.loads(r[0]) if r and r[0] != "{}" else None
        if not info or "memory" not in info:
            info = await detect_mod.detect(cfg.claude.api_key_env)
            save_profile(conn, detected=info)
        else:  # hardware is cheap to re-read and gives live GPU/RAM use; a cached profile can predate a GPU fix
            hw, info["runtimes"] = await asyncio.gather(asyncio.to_thread(detect_mod.hardware, cfg.claude.api_key_env),
                                                        detect_mod.runtimes())
            info.update(hw)
            info["recommendations"] = detect_mod.recommend(info)
        probes = json.loads(r[1]) if r else {}
        return {"local": cfg.local.model_dump(), "running": bool(llamacpp.running_pid(cfg.local.port)) if cfg.local.managed
                else any(rt["running"] for rt in info["runtimes"] if rt["base_url"] == cfg.local.base_url),
                "probe": probes.get(cfg.local.model), "recommendations": info["recommendations"],
                "runtimes": info["runtimes"], "llama": llama_status(),
                "hardware": {"memory": info["memory"], "gpus": info["gpus"]}}

    @app.post("/api/models/start")
    def models_start():
        cfg = config_mod.load()
        if not cfg.local.managed:
            raise HTTPException(400, "this model runs in a server you manage yourself")
        return _job("llama-start", cfg.local.model, lambda j: llamacpp.ensure_running(cfg, j))

    @app.post("/api/models/stop")
    def models_stop():
        llamacpp.stop_all(config_mod.load())
        return {"stopped": True}


    @app.get("/api/memory")
    async def memory_search(request: Request, q: str = "", limit: int = 30, space: str = ""):
        from ..memory.store import ANY, Memory
        u = me(request)
        sp = spaces_mod.get_space(conn, space, u) if space else None
        if space and not sp:
            raise HTTPException(404, "no such space")
        if q.strip():
            mem = app.state.daemon.memory if app.state.daemon else Memory(conn, None)
            items = await mem.search(q, k=min(limit, 50), space_id=sp["id"] if sp else ANY, owner=u)
        else:
            w, a = auth.visible(u)
            where, args = (f" AND {w}", a) if not sp else (f" AND space_id = ? AND {w}", [sp["id"], *a])
            items = [dict(r) for r in conn.execute("SELECT * FROM memories WHERE superseded_by IS NULL" + where +
                                                   " ORDER BY created_at DESC LIMIT ?", (*args, min(limit, 100)))]
        names = {s["id"]: s["name"] for s in spaces_mod.list_spaces(conn, u)}
        return [{**{k: m[k] for k in ("id", "kind", "content", "source_type", "source_ref", "untrusted", "private",
                                      "strength", "created_at")}, "space": names.get(m.get("space_id"))}
                for m in items]

    @app.post("/api/memory")
    async def memory_add(b: MemIn, request: Request):
        from ..memory.store import Memory
        u = me(request)
        if not b.content.strip():
            raise HTTPException(400, "nothing to remember")
        sp = spaces_mod.get_space(conn, b.space, u) if b.space else None
        if b.space and not sp:
            raise HTTPException(400, "no such space")
        mem = app.state.daemon.memory if app.state.daemon else Memory(conn, None)
        mid = await mem.add("procedural" if b.procedural else "semantic", b.content.strip(), "user", "app",
                            untrusted=False, private=b.private, actor=actor(), space_id=sp["id"] if sp else None,
                            owner_id=u.id)
        return {"id": mid}


    @app.get("/api/settings")
    def settings_get():
        cfg = config_mod.load()
        return {"local": cfg.local.model_dump(), "claude": {**cfg.claude.model_dump(exclude={"prices"}),
                                                           "enabled": bool(cfg.claude.worker)},
                "public_enabled": cfg.public.enabled,
                "budget": cfg.budget.model_dump(), "harness": cfg.harness.model_dump(),
                "autonomy": [a.model_dump() for a in cfg.autonomy], "proactive": cfg.proactive.enabled,
                "quiet_hours": cfg.proactive.quiet_hours, "updates": cfg.updates.mode, "update_channel": cfg.updates.channel, "keep_awake": cfg.daemon.keep_awake, "desktop": cfg.desktop.enabled,
                "claude_status": _claude_status(cfg), "harnesses": harness_mod.available(cfg),
                "notify": {"channels": notify_mod.channels(cfg), "events": cfg.notify.events, **cfg.notify.model_dump()},
                "connectors_cfg": cfg.connectors.model_dump(), "env": _env_status(cfg),
                "connectors": connectors_mod.status(cfg),
                "config_path": str(config_mod.config_path())}

    @app.post("/api/settings")
    def settings_set(b: SettingsIn):
        cfg = config_mod.load()
        if b.daily_usd is not None or b.per_task_usd is not None:
            d = cfg.budget.daily_usd if b.daily_usd is None else b.daily_usd
            t = cfg.budget.per_task_usd if b.per_task_usd is None else b.per_task_usd
            if not (0 <= t <= d <= 1000):
                raise HTTPException(400, "caps must satisfy 0 <= per-task <= daily <= 1000")
            cfg.budget.daily_usd, cfg.budget.per_task_usd = d, t
        if b.harness is not None:
            if b.harness not in ("builtin", "pi", "opencode"):
                raise HTTPException(400, "unknown harness")
            cfg.harness.local = b.harness
        if b.claude_auth is not None:
            if b.claude_auth not in ("api_key", "account", "google_cloud", "vertex"):
                raise HTTPException(400, "unknown sign-in method")
            cfg.claude.auth = b.claude_auth
        if b.claude_enabled is not None:
            if b.claude_enabled:
                cat = yaml.safe_load(detect_mod.CATALOG.read_text())["claude"]
                cfg.claude.planner = cfg.claude.planner or cat["planner"]
                cfg.claude.reviewer = cfg.claude.reviewer or cat["reviewer"]
                cfg.claude.worker = cfg.claude.worker or cat["worker"]
                for name, p in cat["prices"].items():
                    cfg.claude.prices.setdefault(name, Price(**p))
            else:
                cfg.claude.planner = cfg.claude.reviewer = cfg.claude.worker = ""
        if b.claude_backend is not None:
            if b.claude_backend not in ("api", "claude_code"):
                raise HTTPException(400, "unknown Claude backend")
            if b.claude_backend == "claude_code" and cfg.public.enabled:
                raise HTTPException(400, "Claude Code is disabled in public mode")
            cfg.claude.backend = b.claude_backend
        if b.claude_ask_first is not None:
            cfg.claude.ask_first = b.claude_ask_first
        if b.claude_timeout_s is not None:
            if not 1 <= b.claude_timeout_s <= 3600:
                raise HTTPException(400, "Claude timeout must be from 1 to 3600 seconds")
            cfg.claude.timeout_s = b.claude_timeout_s
        if b.claude_max_daily_runs is not None:
            if not 1 <= b.claude_max_daily_runs <= 10000:
                raise HTTPException(400, "daily Claude run cap must be from 1 to 10000")
            cfg.claude.max_daily_runs = b.claude_max_daily_runs
        if b.claude_max_runs_per_task is not None:
            if not 1 <= b.claude_max_runs_per_task <= 100:
                raise HTTPException(400, "per-task Claude run cap must be from 1 to 100")
            cfg.claude.max_runs_per_task = b.claude_max_runs_per_task
        if b.proactive is not None:
            cfg.proactive.enabled = b.proactive
        if b.keep_awake is not None:
            cfg.daemon.keep_awake = b.keep_awake
        if b.desktop is not None:
            cfg.desktop.enabled = b.desktop
        if b.quiet_hours is not None:
            try:
                cfg.proactive.quiet_hours = config_mod.ProactiveCfg.check_quiet(b.quiet_hours)
            except ValueError as e:
                raise HTTPException(400, str(e))
        if b.updates is not None:
            if b.updates not in ("auto", "ask", "off"):
                raise HTTPException(400, "updates must be auto, ask or off")
            cfg.updates.mode = b.updates
        if b.update_channel is not None:
            if b.update_channel not in ("stable", "beta"):
                raise HTTPException(400, "update_channel must be stable or beta")
            cfg.updates.channel = b.update_channel
            updater.save_state(checked_at=None)  # look at the other channel on the next pass
        config_mod.save(cfg)
        audit.log(conn, actor(), "settings_changed", b.model_dump(exclude_none=True))
        if app.state.daemon:
            app.state.daemon.reload()
        return settings_get()

    @app.post("/api/settings/folders")
    def folders_set(b: FolderIn):
        """Share a folder (L0 read-only, L1 read-write via the sandbox), change its access, or stop sharing it."""
        cfg = config_mod.load()
        key = str(Path(b.path).expanduser().resolve())
        rest = [r for r in cfg.autonomy if os.path.realpath(os.path.expanduser(r.path)) != key]
        cfg.autonomy = rest if b.remove else [*rest, folder_rule(b.path, b.level)]
        config_mod.save(cfg)
        audit.log(conn, actor(), "folder_access", {"path": key, "level": None if b.remove else b.level})
        if app.state.daemon:
            app.state.daemon.reload()
        return settings_get()

    @app.get("/api/connectors")
    def connectors_status():
        return connectors_mod.status(config_mod.load())

    @app.post("/api/connectors/google/login")
    def connectors_google():
        cfg = config_mod.load()
        if not cfg.connectors.google_client_id:
            raise HTTPException(400, "set connectors.google_client_id in the config file first")
        audit.log(conn, actor(), "connector_login_started", {"account": "google"})
        return _job("google-login", "google", lambda j: connectors_mod.google_login(cfg, j))

    # ---------- sections of the config the app can edit (never secrets: those go to the vault) ----------

    from .. import vault

    ENV_FIELDS = {"notify": ("discord_token_env", "telegram_token_env", "ntfy_topic_env"),
                  "connectors": ("github_token_env", "google_client_secret_env", "linear_api_key_env",
                                 "notion_token_env", "composio_api_key_env")}

    def _check_section(name: str, merged: dict) -> None:
        for f in ENV_FIELDS.get(name, ()):
            if merged.get(f) and not vault.NAME.match(merged[f]):
                raise ValueError(f"{f}: env var names use capitals, digits and underscores")
        if name == "notify":
            for f in ("discord_user_id", "telegram_chat_id"):
                v = str(merged.get(f) or "")
                if v and not re.fullmatch(r"-?\d{1,20}", v):
                    raise ValueError(f"{f} is a number (your Discord user id or Telegram chat id)")
            if not str(merged.get("ntfy_server", "")).startswith("https://"):
                raise ValueError("the ntfy server must start with https://")
        if name == "connectors":
            for r in merged.get("github_repos") or []:
                if not re.fullmatch(r"[\w.-]+/[\w.-]+", r):
                    raise ValueError(f"repositories look like owner/name, not {r!r}")
            cid = merged.get("google_client_id") or ""
            if cid and not cid.endswith(".apps.googleusercontent.com"):
                raise ValueError("a Google client id ends with .apps.googleusercontent.com")
            if merged.get("linear_team") and not re.fullmatch(r"[A-Z0-9]{1,10}", merged["linear_team"]):
                raise ValueError("a Linear team key looks like KAO")
        if name == "stocks":
            _check_symbol(merged.get("benchmark", ""))
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(merged.get("daily_after", ""))):
                raise ValueError("the daily run time is HH:MM, New York time")

    def _check_symbol(s):
        from ..stocks.data import clean_symbol
        clean_symbol(s)

    def _section(name: str, patch: dict, request: Request) -> dict:
        from pydantic import ValidationError
        cfg = config_mod.load()
        merged = {**getattr(cfg, name).model_dump(), **patch}
        try:
            _check_section(name, merged)
            new = type(getattr(cfg, name)).model_validate(merged)
        except (ValueError, ValidationError) as e:
            msg = e.errors()[0]["msg"] if isinstance(e, ValidationError) else str(e)
            raise HTTPException(400, msg)
        setattr(cfg, name, new)
        config_mod.save(cfg)
        audit.log(conn, f"human:{me(request).name if me(request).id else 'ui'}", "settings_changed",
                  {"section": name, "fields": sorted(patch)})
        if app.state.daemon:
            app.state.daemon.reload()
        return new.model_dump()

    def _env_status(cfg) -> dict:
        names = {getattr(getattr(cfg, sec), f) for sec, fs in ENV_FIELDS.items() for f in fs} | {cfg.claude.api_key_env}
        stored = set(vault.stored_names())
        return {n: {"set": bool(os.environ.get(n)), "stored": n in stored} for n in sorted(x for x in names if x)}

    @app.post("/api/settings/notify")
    def settings_notify(patch: dict, request: Request):
        return _section("notify", patch, request)

    @app.post("/api/settings/connectors")
    def settings_connectors(patch: dict, request: Request):
        return _section("connectors", patch, request)

    @app.post("/api/stocks/rules")
    def stocks_rules(patch: dict, request: Request):
        patch.pop("enabled", None)  # its own switch
        return _section("stocks", patch, request)

    @app.get("/api/settings/secrets")
    def secrets_status():
        return _env_status(config_mod.load())

    @app.post("/api/settings/secrets")
    def secrets_set(b: SecretIn, request: Request):
        try:
            if b.value:
                vault.set_secret(b.name, b.value)
            else:
                vault.delete_secret(b.name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        audit.log(conn, f"human:{me(request).name if me(request).id else 'ui'}", "secret_saved" if b.value
                  else "secret_deleted", {"name": b.name})  # the name only, never the value
        return _env_status(config_mod.load())

    @app.post("/api/notify/test")
    async def notify_test():
        from types import SimpleNamespace
        cfg = config_mod.load()
        if not notify_mod.channels(cfg):
            raise HTTPException(400, "no alert channel is set up (notify: in tandem.yaml, secrets in env vars)")
        nt = notify_mod.Notifier(SimpleNamespace(cfg=cfg, conn=conn, poke=lambda: None))
        try:
            return await nt.send("Tandem test", "If you can read this, alerts work.", "notify")
        finally:
            await nt.http.aclose()

    # ---------- spaces and agents ----------

    def _space(sid, request):
        s = spaces_mod.get_space(conn, sid, me(request))
        if not s:
            raise HTTPException(404, "no such space")
        return s

    def _agent(aid, request):
        a = spaces_mod.get_agent(conn, aid, me(request))
        if not a:
            raise HTTPException(404, "no such agent")
        return a

    @app.get("/api/spaces")
    def spaces_list(request: Request):
        out = spaces_mod.list_spaces(conn, me(request))
        for s in out:
            s["recent"] = [dict(r) for r in conn.execute(
                "SELECT id, title, status, agent_id, updated_at FROM tasks WHERE space_id=? AND parent_id IS NULL"
                " ORDER BY updated_at DESC LIMIT 8", (s["id"],))]
        return {"spaces": out, "templates": spaces_mod.TEMPLATES, "events": list(spaces_mod.ALERT_EVENTS),
                "accounts": list(spaces_mod.ACCOUNTS), "kinds": list(spaces_mod.KINDS), "tints": list(spaces_mod.TINTS)}

    @app.post("/api/spaces")
    def spaces_create(b: SpaceIn, request: Request):
        u = me(request)
        _check_scope(u, b.scope)
        if b.accounts and not u.admin:
            raise HTTPException(403, "connected accounts belong to the admin")
        try:
            return {"id": spaces_mod.create_space(conn, b.name, actor(), description=b.description,
                                                  scope_dir=b.scope or None, alert_events=b.alert_events,
                                                  accounts=b.accounts, user=u, kind=b.kind, tint=b.tint)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/spaces/{sid}")
    def spaces_update(sid: str, b: SpaceUpdate, request: Request):
        u = me(request)
        s = _space(sid, request)
        if b.accounts and not u.admin:
            raise HTTPException(403, "connected accounts belong to the admin")
        try:
            spaces_mod.update_space(conn, s["id"], actor(), u, **b.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _space(s["id"], request)

    @app.post("/api/spaces/{sid}/archive")
    def spaces_archive(sid: str, request: Request):
        spaces_mod.archive_space(conn, _space(sid, request)["id"], actor(), me(request))
        return {"archived": True}

    @app.post("/api/spaces/{sid}/agents")
    def agents_create(sid: str, b: AgentIn, request: Request):
        s = _space(sid, request)
        try:
            return {"id": spaces_mod.create_agent(conn, s["id"], actor(), user=me(request), **b.model_dump())}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/agents/{aid}")
    def agents_update(aid: str, b: AgentUpdate, request: Request):
        a = _agent(aid, request)
        try:
            spaces_mod.update_agent(conn, a["id"], actor(), me(request), **b.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _agent(a["id"], request)

    @app.post("/api/agents/{aid}/run")
    def agents_run(aid: str, request: Request):
        tid = spaces_mod.run_agent(conn, _agent(aid, request)["id"], actor(), me(request))
        if app.state.daemon:
            app.state.daemon.poke()
        return {"task": tid}

    @app.post("/api/agents/{aid}/delete")
    def agents_delete(aid: str, request: Request):
        spaces_mod.delete_agent(conn, _agent(aid, request)["id"], actor(), me(request))
        return {"deleted": True}

    # ---------- stocks (paper trading only) ----------

    from ..stocks import desk as desk_mod, paper as paper_mod

    def _cfg():
        return app.state.daemon.cfg if app.state.daemon else config_mod.load()

    @app.get("/api/stocks")
    def stocks_state():
        return desk_mod.snapshot(conn, _cfg())

    @app.post("/api/stocks/watchlist")
    def stocks_watch(b: SymbolIn):
        try:
            if b.remove:
                desk_mod.remove_symbol(conn, b.symbol, actor())
            else:
                desk_mod.add_symbol(conn, b.symbol, actor())
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"watchlist": desk_mod.watchlist(conn)}

    @app.post("/api/stocks/alerts")
    def stocks_alert(b: AlertIn):
        try:
            return {"id": desk_mod.add_alert(conn, b.symbol, b.op, b.price, actor())}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/stocks/alerts/{aid}/delete")
    def stocks_alert_delete(aid: str):
        n = conn.execute("UPDATE stock_alerts SET status='deleted' WHERE id=? AND status != 'deleted'", (aid,)).rowcount
        if not n:
            raise HTTPException(404, "no such alert")
        audit.log(conn, actor(), "stock_alert_deleted", {"id": aid})
        return {"deleted": True}

    @app.post("/api/stocks/run")
    async def stocks_run():
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
            sm = await desk_mod.daily(conn, _cfg(), http, actor=actor())
        return {k: v for k, v in sm.items() if k != "rows"}

    @app.post("/api/stocks/enable")
    def stocks_enable(b: EnableIn):
        cfg = config_mod.load()
        cfg.stocks.enabled = b.enabled
        config_mod.save(cfg)
        audit.log(conn, actor(), "settings_changed", {"stocks_enabled": b.enabled})
        if app.state.daemon:
            app.state.daemon.reload()
        return {"enabled": b.enabled}

    @app.post("/api/stocks/reset")
    def stocks_reset():
        paper_mod.reset(conn, _cfg(), actor())
        conn.execute("DELETE FROM kv WHERE key=?", (desk_mod.LAST_DAY,))
        return {"reset": True}

    @app.get("/api/status")
    def status(request: Request):
        u = me(request)
        cfg = app.state.daemon.cfg if app.state.daemon else config_mod.load()
        w, a = auth.visible(u)
        counts = dict(conn.execute(f"SELECT status, COUNT(*) FROM tasks WHERE parent_id IS NULL AND {w}"
                                   " GROUP BY status", a).fetchall())
        return {"version": resources.version(), "daemon": bool(app.state.daemon), "killed": killswitch.engaged(),
                "running": len(app.state.daemon.running) if app.state.daemon else 0,
                "local_model": cfg.local.model, "claude_model": cfg.claude.worker or None,
                "provider": cfg.local.provider, "managed": cfg.local.managed, "harness": cfg.harness.local,
                "claude_auth": cfg.claude.auth,
                "spent_today": round(cost.spent_today(conn), 4) if u.admin else None, "daily_cap": cfg.budget.daily_usd,
                "counts": counts, "approvals": len(approvals_mod.pending(conn, u)),
                "proposals": len(proposals_mod.pending(conn)) if u.admin else 0, "proactive": cfg.proactive.enabled,
                "quiet": cfg.proactive.quiet_now(),
                "update": updater.view() if u.admin else None,
                "user": {"name": u.name, "admin": u.admin, "public": pub.enabled,
                         "own_model": bool(u.id and accounts_mod.get(conn, u.id))}}

    @app.get("/api/board")
    def board(request: Request):
        return board_fn(conn, me(request))

    def _task(request: Request, task_id: str) -> dict:
        t = tasks.get(conn, task_id)
        if not t or not auth.can_see(me(request), t["owner_id"]):
            raise HTTPException(404, "no such task")
        return t

    @app.get("/api/tasks/{task_id}")
    def task_detail(task_id: str, request: Request):
        t = _task(request, task_id)
        runs = [dict(r) for r in conn.execute(
            "SELECT id, attempt, provider, model, role, route_reason, status, fail_signal, fail_detail, tainted, steps,"
            " cost_usd, diff, sandbox_ref IS NOT NULL AS has_sandbox, started_at, ended_at FROM runs WHERE task_id=?"
            " ORDER BY started_at", (task_id,))]
        kids = [dict(r) for r in conn.execute("SELECT id, title, status FROM tasks WHERE parent_id=? ORDER BY created_at",
                                              (task_id,))]
        cfg = app.state.daemon.cfg if app.state.daemon else config_mod.load()
        held = [t] + [tasks.get(conn, k["id"]) for k in kids if k["status"] == "held_for_claude"]
        asks = (_can_escalate(me(request)) and (cfg.claude.ask_first or cfg.claude.backend == "claude_code")
                and not t["pin_local"] and t["status"] == "held_for_claude"
                and any("claude_ok" not in x["tags"] for x in held))
        # the same view the chat card uses, so Activity can apply or discard changes too
        return {"task": t, "runs": runs, "children": kids, "can_allow_claude": asks, "view": _task_view(task_id, _can_escalate(me(request)))}

    @app.post("/api/tasks")
    def new_task(b: TaskIn, request: Request):
        u = me(request)
        if not b.spec.strip():
            raise HTTPException(400, "describe the task")
        _check_scope(u, b.scope)
        if b.verify and not u.admin:
            raise HTTPException(403, "only an admin can set a verify command (it runs on this machine)")
        tags = b.tags + (["team"] if b.team else [])
        if not _can_escalate(u):
            tags = [t for t in tags if t != "claude_ok"]  # no account of theirs to spend
        from .. import criteria as criteria_mod
        crit = criteria_mod.parse(b.criteria)
        if any(c["kind"] == "command" for c in crit) and not u.admin:
            raise HTTPException(403, "only an admin can add a command to run (it runs on this machine)")
        tid = tasks.create(conn, b.spec, scope_dir=b.scope or None, tags=tags, owner_id=u.id,
                           verify=b.verify or None, pin_local=b.pin_local, source="ui", criteria=crit or None,
                           actor=f"human:{u.name if u.id else 'ui'}")
        if app.state.daemon:
            app.state.daemon.poke()
        return {"id": tid}

    def _sandboxed_run(task_id: str):
        r = conn.execute("SELECT diff, sandbox_ref FROM runs WHERE task_id=? AND sandbox_ref IS NOT NULL"
                         " ORDER BY (status='succeeded') DESC, started_at DESC LIMIT 1", (task_id,)).fetchone()
        if not r:
            raise HTTPException(404, "no sandbox for this task")
        return r

    @app.post("/api/tasks/{task_id}/apply")
    def apply_diff(task_id: str, request: Request, b: ApplyIn | None = None):
        t = _task(request, task_id)
        from .. import criteria as criteria_mod
        failed = [c["text"] for c in criteria_mod.load(t) if c.get("kind") == "command" and c.get("status") == "failed"]
        if failed and not (b and b.force):  # a failed "done when" command: only an explicit "apply anyway"
            raise HTTPException(409, f"a done-when command failed ({failed[0][:80]}); apply anyway to override")
        r = _sandboxed_run(task_id)
        try:
            sandbox_mod.apply(sandbox_mod.Sandbox.from_ref(r["sandbox_ref"]), r["diff"] or "")
        except sandbox_mod.SandboxError as e:
            raise HTTPException(409, str(e))
        audit.log(conn, actor(), "diff_applied", {"bytes": len(r["diff"] or "")}, task_id=task_id)
        if failed:
            audit.log(conn, actor(), "applied_despite_failed_criteria", {"failed": failed[:5]}, task_id=task_id)
        return {"applied": True}

    @app.post("/api/tasks/{task_id}/discard")
    def discard(task_id: str, request: Request):
        _task(request, task_id)
        r = _sandboxed_run(task_id)
        sandbox_mod.Sandbox.from_ref(r["sandbox_ref"]).remove()
        audit.log(conn, actor(), "sandbox_discarded", {}, task_id=task_id)
        return {"discarded": True}

    def _can_escalate(u: auth.User) -> bool:
        """Admins decide on the machine's Claude; anyone else only on their own model account."""
        return u.admin or accounts_mod.get(conn, u.id) is not None

    @app.post("/api/tasks/{task_id}/allow-claude")
    def allow_claude(task_id: str, request: Request):
        u = me(request)
        _task(request, task_id)
        if not _can_escalate(u):
            raise HTTPException(403, "add your own model account under Account first")
        try:
            requeued = tasks.allow_claude(conn, task_id, f"human:{u.name if u.id else 'ui'}")
        except ValueError as e:
            raise HTTPException(409, str(e))
        if app.state.daemon:
            app.state.daemon.poke()
        return {"allowed": True, "requeued": requeued}

    @app.get("/api/approvals")
    def list_approvals(request: Request):
        return approvals_mod.pending(conn, me(request))

    @app.post("/api/approvals/{aid}")
    def decide(aid: str, b: DecideIn, request: Request):
        u = me(request)
        r = conn.execute("SELECT t.owner_id FROM approvals a JOIN runs r ON a.run_id=r.id JOIN tasks t ON r.task_id=t.id"
                         " WHERE a.id=?", (aid,)).fetchone()
        if not r or not auth.can_see(u, r["owner_id"]):
            raise HTTPException(404, "no such approval")
        try:
            return {"status": approvals_mod.decide(conn, aid, b.approve, f"human:{u.name if u.id else 'ui'}", b.note)}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/proposals")
    def list_proposals():
        return proposals_mod.pending(conn)

    @app.post("/api/proposals/{pid}")
    def decide_proposal(pid: str, b: DecideIn):
        try:
            if b.approve:
                tid = proposals_mod.accept(conn, pid, actor(), b.note)
                if app.state.daemon:
                    app.state.daemon.poke()
                return {"task": tid}
            proposals_mod.reject(conn, pid, actor(), b.note)
            return {"rejected": True}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/kill")
    def kill(request: Request):  # anyone signed in may stop everything; only an admin can resume
        if app.state.daemon:
            took = app.state.daemon.kill("dashboard", actor=actor())
        else:
            killswitch.engage("dashboard")
            audit.log(conn, actor(), "kill_engaged", {"reason": "dashboard"})
            took = 0.0
        return {"killed": True, "seconds": round(took, 4)}

    @app.post("/api/kill/release")
    def release():
        if app.state.daemon:
            app.state.daemon.release(actor=actor())
        else:
            killswitch.release()
            audit.log(conn, actor(), "kill_released", {})
        return {"killed": False}

    @app.get("/api/audit")
    def audit_tail(n: int = 40, verify: bool = False):
        ok, bad = audit.verify(conn) if verify else (None, None)  # O(log size): on demand only
        return {"verified": ok, "broken_at": bad,
                "entries": [dict(r) for r in audit.tail(conn, min(max(n, 1), 500))][::-1]}

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str, request: Request):
        """Stop one task (and its plan steps). Its sandbox is kept, so nothing is lost."""
        t = _task(request, task_id)
        u = me(request)
        actor = f"human:{u.name if u.id else 'ui'}"
        if t["status"] in ("done", "failed", "cancelled"):
            return {"cancelled": False, "status": t["status"]}
        d = app.state.daemon
        was_running = d.cancel(task_id, "stopped by you") if d else False
        if was_running:
            await asyncio.sleep(0.05)  # let the cancellation reach the agent loop
        ids = [task_id] + [r["id"] for r in conn.execute(
            "SELECT id FROM tasks WHERE parent_id=? AND status NOT IN ('done','failed','cancelled')", (task_id,))]
        for i in ids:
            conn.execute("UPDATE approvals SET status='expired', decided_by=?, decided_at=? WHERE status='pending'"
                         " AND run_id IN (SELECT id FROM runs WHERE task_id=?)", (actor, now(), i))
            conn.execute("UPDATE runs SET status='killed', ended_at=? WHERE task_id=? AND status='running'", (now(), i))
            if tasks.get(conn, i)["status"] not in ("done", "failed", "cancelled"):
                tasks.set_status(conn, i, "cancelled", "stopped by you", actor=actor)
        audit.log(conn, actor, "task_cancelled", {"running": was_running}, task_id=task_id)
        return {"cancelled": True, "status": "cancelled"}

    # ---------- the Today card, playbooks, the About you profile ----------

    from .. import today as today_mod, playbooks as playbooks_mod, profile as profile_mod

    @app.get("/api/today")
    async def today(request: Request, space: str = ""):
        u = me(request)
        sp = spaces_mod.get_space(conn, space, u) if space else None
        if space and not sp:
            raise HTTPException(404, "no such space")
        return await today_mod.build(conn, _cfg(), u, sp)

    @app.get("/api/playbooks")
    def playbooks_list(request: Request, space: str = ""):
        u = me(request)
        sp = spaces_mod.get_space(conn, space, u) if space else None
        return {"playbooks": playbooks_mod.listing(conn, u, sp["id"] if sp else None)}

    @app.post("/api/playbooks")
    def playbooks_create(b: PlaybookIn, request: Request):
        u = me(request)
        _check_scope(u, b.scope)
        sp = spaces_mod.get_space(conn, b.space, u) if b.space else None
        if b.space and not sp:
            raise HTTPException(400, "no such space")
        from .. import criteria as criteria_mod
        if any(c["kind"] == "command" for c in criteria_mod.parse(b.criteria)) and not u.admin:
            raise HTTPException(403, "only an admin can add a command to run (it runs on this machine)")
        try:
            pid = playbooks_mod.create(conn, u, b.name, b.text, space_id=sp["id"] if sp else None, scope_dir=b.scope,
                                       criteria=b.criteria, actor=f"human:{u.name if u.id else 'ui'}")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return playbooks_mod.get(conn, u, pid)

    @app.post("/api/playbooks/{pid}")
    def playbooks_update(pid: str, b: PlaybookUpdate, request: Request):
        u = me(request)
        if b.scope:
            _check_scope(u, b.scope)
        sp = None
        if b.space:
            sp = spaces_mod.get_space(conn, b.space, u)
            if not sp:
                raise HTTPException(400, "no such space")
        try:
            return playbooks_mod.update(conn, u, pid, actor=f"human:{u.name if u.id else 'ui'}", name=b.name,
                                        text=b.text, enabled=b.enabled, criteria=b.criteria, scope_dir=b.scope,
                                        space_id=(sp["id"] if sp else ("" if b.space == "" else None)))
        except LookupError:
            raise HTTPException(404, "no such playbook")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/playbooks/{pid}/delete")
    def playbooks_delete(pid: str, request: Request):
        u = me(request)
        try:
            playbooks_mod.delete(conn, u, pid, f"human:{u.name if u.id else 'ui'}")
        except LookupError:
            raise HTTPException(404, "no such playbook")
        return {"deleted": True}

    def _memory():
        from ..memory.store import Memory
        return app.state.daemon.memory if app.state.daemon else Memory(conn, None)

    @app.get("/api/profile")
    def profile_get(request: Request):
        return profile_mod.get(conn, me(request))

    @app.post("/api/profile")
    async def profile_set(b: ProfileIn, request: Request):
        u = me(request)
        try:
            return await profile_mod.set_section(conn, _memory(), u, b.section, b.text,
                                                 f"human:{u.name if u.id else 'ui'}")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/profile/share")
    async def profile_share(b: ShareIn, request: Request):
        u = me(request)
        return await profile_mod.set_shared(conn, _memory(), u, b.enabled, f"human:{u.name if u.id else 'ui'}")

    # ---------- stock cards for the chat (numbers from code, paper only) ----------

    from ..stocks import analysis as analysis_mod, data as stock_data

    async def _stock_analysis(symbol: str, news: bool = False) -> dict:
        try:
            sym = stock_data.clean_symbol(symbol)
        except ValueError as e:
            raise HTTPException(400, str(e))
        cfg = _cfg()
        bench = stock_data.clean_symbol(cfg.stocks.benchmark)
        need = [x for x in (sym, bench) if desk_mod.refresh_due(conn, x)]  # missing, or behind the last close (hourly)
        headlines, errors = [], {}
        if need or news:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as http:
                if need:
                    errors = await desk_mod.refresh(conn, http, need)
                if news:
                    try:
                        headlines = await stock_data.fetch_news(http, sym, 5)
                    except Exception as e:  # headlines are optional; the numbers stand on their own
                        errors["news"] = type(e).__name__
        out = analysis_mod.analyze(conn, cfg, sym)
        out["news"], out["errors"] = headlines, errors
        return out

    @app.get("/api/stocks/analyze/{symbol}")
    async def stocks_analyze(symbol: str, news: bool = False):
        return await _stock_analysis(symbol, news)

    @app.get("/api/stocks/watchlist")
    def stocks_watchlist():
        return analysis_mod.watchlist(conn, _cfg())

    @app.get("/api/stocks/journal")
    def stocks_journal(n: int = 20):
        return analysis_mod.journal(conn, _cfg(), max(1, min(n, 100)))

    CARD_COMMANDS = ("stocks", "analyze", "compare", "watchlist", "journal", "today")

    @app.post("/api/chat/card")
    async def chat_card(b: CardIn, request: Request):
        """Run a chat command and keep its card in the conversation.

        The card's numbers come from the same code the GET routes use, never from a model, and the row is
        written to `chat` so it is still there after a reload.
        """
        u = me(request)
        cmd = b.command.strip().lower()
        if cmd not in CARD_COMMANDS:
            raise HTTPException(400, f"no such card: {b.command}")
        if cmd != "today" and not u.admin:  # the paper desk is the admin's, as in Today and the slash commands
            raise HTTPException(403, "the paper desk is the admin's")
        syms = [x for x in re.split(r"[\s,]+", b.args.strip().upper()) if x][:2]
        if cmd in ("analyze", "compare") and not syms:
            raise HTTPException(400, f"/{cmd} needs a ticker")
        sp = spaces_mod.get_space(conn, b.space, u) if b.space else None
        if b.space and not sp:
            raise HTTPException(400, "no such space")
        if b.thread_id:
            th = threads_mod.get(conn, u, b.thread_id)
            if not th:
                raise HTTPException(404, "no such chat")
        else:
            th = None if b.new_thread else threads_mod.latest(conn, u, sp["id"] if sp else None)
        if not th:
            th = threads_mod.get(conn, u, threads_mod.create(conn, u, f"/{cmd}" + (f" {b.args.strip()}" if b.args.strip() else ""),
                                                             sp["id"] if sp else None))
        if cmd == "today":  # the same card an empty chat shows, built for this person and space only
            kind, title, data = "today", "Today", await today_mod.build(conn, _cfg(), u, sp)
        elif cmd == "stocks":
            kind, title, data = "stock_desk", "Stock desk", desk_mod.snapshot(conn, _cfg())
        elif cmd == "watchlist":
            kind, title, data = "stock_watchlist", "Watchlist", analysis_mod.watchlist(conn, _cfg())
        elif cmd == "journal":
            kind, title, data = "stock_journal", "Paper journal", analysis_mod.journal(conn, _cfg(), 20)
        elif cmd == "analyze":
            data = await _stock_analysis(syms[0], news=True)
            kind, title = "stock_analysis", f"{data['symbol']} analysis"
        else:
            first = await _stock_analysis(syms[0])
            second = await _stock_analysis(syms[1]) if len(syms) > 1 else None
            kind, title, data = "stock_compare", " vs ".join(x["symbol"] for x in (first, second) if x), {"a": first, "b": second}
        cid = conn.execute("INSERT INTO chat (role, text, owner_id, thread_id, kind, data, created_at) VALUES"
                           " ('note', ?, ?, ?, ?, ?, ?)",
                           (title, u.id, th["id"], kind, json.dumps(data, default=str), now())).lastrowid
        threads_mod.touch(conn, th["id"])
        return {"id": cid, "thread_id": th["id"], "kind": kind, "title": title,
                "created_at": conn.execute("SELECT created_at FROM chat WHERE id=?", (cid,)).fetchone()[0]}

    @app.get("/api/proposals/declined")
    def proposals_declined(n: int = 5):
        rows_ = conn.execute("SELECT id, title, feedback, decided_at FROM proposals WHERE status='rejected'"
                             " AND feedback IS NOT NULL AND feedback != '' ORDER BY decided_at DESC LIMIT ?",
                             (max(1, min(n, 20)),)).fetchall()
        return [dict(r) for r in rows_]

    # ---------- live updates (Server-Sent Events); the app polls when this isn't available ----------

    # Renaming a chat is not here on purpose: it is bookkeeping, not something that happened in the conversation.
    STREAM_EVENTS = ("task_created", "task_status", "approval_requested", "approval_decided", "approval_expired",
                     "claude_allowed", "kill_engaged", "kill_released", "proposal_created", "proposal_accepted",
                     "proposal_rejected", "diff_applied", "sandbox_discarded", "task_cancelled",
                     "reminder_saved")

    @app.get("/api/events")
    async def events(request: Request, since: int = -1, max_s: float = 25.0):
        import time as time_mod
        u = me(request)
        head = request.headers.get("last-event-id", "")
        last = int(head) if head.isdigit() else since
        if last < 0:
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
        q = ",".join("?" * len(STREAM_EVENTS))
        owners: dict[str, str | None] = {}

        def visible_row(r) -> bool:
            if not r["task_id"]:
                return r["event"] in ("kill_engaged", "kill_released") or u.admin
            if r["task_id"] not in owners:
                t = conn.execute("SELECT owner_id FROM tasks WHERE id=?", (r["task_id"],)).fetchone()
                owners[r["task_id"]] = t["owner_id"] if t else "?"
            return auth.can_see(u, owners[r["task_id"]])

        async def gen():
            nonlocal last
            yield "retry: 3000\n\n"
            t0 = time_mod.monotonic()
            while time_mod.monotonic() - t0 < max(0.2, min(max_s, 60)):
                rows_ = conn.execute(f"SELECT id, event, task_id FROM audit_log WHERE id > ? AND event IN ({q})"
                                     " ORDER BY id LIMIT 100", (last, *STREAM_EVENTS)).fetchall()
                for r in rows_:
                    last = r["id"]
                    if visible_row(r):
                        yield f"id: {r['id']}\nevent: change\ndata: {json.dumps({'event': r['event'], 'task': r['task_id']})}\n\n"
                if not rows_:
                    last = max(last, 0)
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.4)
            yield ": bye\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/quit")
    def quit_tandem():
        """Quit Tandem from the app: agents stop, the daemon exits cleanly (the window can then close)."""
        audit.log(conn, actor(), "quit_requested", {})
        fn = getattr(app.state, "quit", None)
        if fn:
            fn()
        return {"quitting": bool(fn)}

    # ---------- health, backups, problem reports ----------

    async def _health():
        return await asyncio.to_thread(care.check, config_mod.load())

    @app.get("/api/care")
    async def care_view():
        checks, _ = await _health()
        return {"checks": checks, "backups": care.listing()}

    def _named(folder: Path, name: str, kind: str) -> Path:
        p = folder / name
        if not re.fullmatch(rf"tandem-{kind}-[\d-]+\.zip", name) or not p.is_file():
            raise HTTPException(404, f"no such {kind}")
        return p

    @app.post("/api/care/backup")
    def care_backup():
        try:
            p = care.backup()
        except (OSError, sqlite3.Error) as e:
            raise HTTPException(500, f"couldn't write the backup ({e}); check free disk space") from None
        audit.log(conn, actor(), "backup_made", {"file": p.name, "bytes": p.stat().st_size})
        return {"name": p.name, "size": p.stat().st_size}

    @app.get("/api/care/backup/{name}")
    def care_backup_get(name: str):
        return FileResponse(_named(care.backups(), name, "backup"), media_type="application/zip", filename=name)

    @app.post("/api/care/restore")
    def care_restore(b: NameIn):
        p = _named(care.backups(), b.name, "backup")
        try:
            care.stage_restore(p)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        audit.log(conn, actor(), "restore_staged", {"file": p.name})
        fn = getattr(app.state, "quit", None)
        if fn:  # the app window starts the service again, which puts the backup in place before opening the database
            threading.Timer(1, fn).start()
        return {"restarting": bool(fn)}

    @app.post("/api/care/report")
    async def care_report():
        checks, hw = await _health()
        p = await asyncio.to_thread(care.report, checks, hw)
        audit.log(conn, actor(), "report_made", {"file": p.name})
        return {"name": p.name, "size": p.stat().st_size}

    @app.get("/api/care/report/{name}")
    def care_report_get(name: str):
        return FileResponse(_named(home() / "reports", name, "report"), media_type="application/zip", filename=name)

    @app.get("/api/threads/{thread_id}/export")
    def thread_export(thread_id: str, request: Request):
        th = threads_mod.get(conn, me(request), thread_id)
        if not th:
            raise HTTPException(404, "no such chat")
        name = re.sub(r"[^\w -]+", "", th["title"]).strip()[:60] or "chat"
        plain = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip() or "chat"
        return Response(care.export_markdown(conn, th), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=\"{plain}.md\"; "
                                                        f"filename*=UTF-8''{urllib.parse.quote(name + '.md')}"})

    # ---------- updates ----------

    @app.get("/api/update")
    def update_get():
        return updater.view()

    @app.post("/api/update/check")
    async def update_check():
        await asyncio.to_thread(updater.check)
        return updater.view()

    @app.post("/api/update/install")
    def update_install(b: UpdateIn):
        s = updater.state()
        if not s.get("available") and b.when != "seen":
            raise HTTPException(409, "there is no update to install")
        if b.when in ("now", "tonight") and not s.get("installable"):
            raise HTTPException(409, "this copy can't update itself; use the download link")
        if b.when == "seen":  # the "updated" / "went back" note in the chat was read
            updater.save_state(seen=(s.get("last_update") or {}).get("at"))
            return updater.view()
        when = {"now": "now", "tonight": updater.next_night(), "later": None, "skip": None}.get(b.when, ...)
        if when is ...:
            raise HTTPException(400, "when must be now, tonight, later, skip or seen")
        updater.save_state(when=when, skip=s["available"] if b.when == "skip" else None if b.when in ("now", "tonight") else s.get("skip"),
                           **({"install_failed": None} if b.when in ("now", "tonight") else {}))
        audit.log(conn, actor(), "update_scheduled", {"to": s["available"], "when": b.when})
        d = app.state.daemon
        if b.when == "now" and d:
            d.holding = True
            for t in list(d.running.values()):  # "Update now" stops agents cleanly; they resume after the restart
                t.cancel()
        return updater.view()

    # ---------- webhooks ----------

    @app.post("/hooks/{name}")
    async def webhook(name: str, request: Request):
        from ..scheduler import create_from_template
        cfg = config_mod.load()
        wh = next((w for w in cfg.webhooks if w.name == name), None)
        if not wh:
            raise HTTPException(404, "no such webhook")
        expected = os.environ.get(wh.token_env, "")
        got = request.headers.get("x-tandem-webhook-token", "")
        if not expected or not secrets.compare_digest(got, expected):
            raise HTTPException(403, "bad webhook token")
        body = (await request.body())[:20000].decode(errors="replace")
        tid = create_from_template(conn, wh.task, "webhook", inputs=[f"payload of webhook {name}:\n{body}"])
        if app.state.daemon:
            app.state.daemon.poke()
        return {"task": tid}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
