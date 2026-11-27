"""FastAPI app: onboarding + dashboard API and static pages. Binds 127.0.0.1 only.

Every state-changing request needs the per-install token in X-Tandem-Token. Browsers can't add that
header cross-origin without a CORS preflight we never answer, so other websites can't drive the API.
The Host check blocks DNS-rebinding.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import audit, config as config_mod
from ..config import AutonomyRule, Price, home
from ..db import now
from ..system import detect as detect_mod
from ..system import probe as probe_mod

STATIC = Path(__file__).parent / "static"
MODEL_NAME = re.compile(r"^[\w.\-:/]{1,128}$")


def token() -> str:
    p = home() / "token"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_urlsafe(24))
        p.chmod(0o600)
    return p.read_text().strip()


class LocalIn(BaseModel):
    base_url: str
    model: str
    embed_model: str = ""
    embed_dim: int | None = None


class ScopeIn(BaseModel):
    path: str
    level: str = "L0"


class SetupIn(BaseModel):
    local: LocalIn
    claude_enabled: bool = False
    daily_usd: float = 2.0
    per_task_usd: float = 0.5
    scopes: list[ScopeIn] = []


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


def build_config(cur: config_mod.Config, s: SetupIn) -> config_mod.Config:
    cfg = cur.model_copy(deep=True)
    if not MODEL_NAME.match(s.local.model):
        raise HTTPException(400, "model name has unexpected characters")
    cfg.local.base_url, cfg.local.model = s.local.base_url, s.local.model
    cfg.local.embed_model = s.local.embed_model
    if s.local.embed_dim:
        cfg.local.embed_dim = s.local.embed_dim
    if s.claude_enabled:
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
    rules = []
    for sc in s.scopes:
        p = Path(sc.path).expanduser()
        if sc.level not in ("L0", "L1"):
            raise HTTPException(400, f"autonomy level must be L0 or L1 (L2 is never granted): {sc.level}")
        if not p.is_dir():
            raise HTTPException(400, f"not a folder: {sc.path}")
        if p.resolve() == Path("/"):
            raise HTTPException(400, "refusing to grant autonomy over /")
        rules.append(AutonomyRule(path=str(p.resolve()), level=sc.level))
    cfg.autonomy = rules
    return cfg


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


def create_app(conn, daemon=None, port: int = 7777) -> FastAPI:
    app = FastAPI(title="Tandem", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.conn, app.state.daemon = conn, daemon
    tok = token()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost", "testserver"}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        hook = request.url.path.startswith("/hooks/")  # authenticated by their own per-hook token
        if not hook and request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"error": "bad host"}, status_code=403)
        if request.method not in ("GET", "HEAD") and not request.url.path.startswith("/hooks/"):
            if not secrets.compare_digest(request.headers.get("x-tandem-token", ""), tok):
                return JSONResponse({"error": "missing or bad X-Tandem-Token"}, status_code=403)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    def page(name: str) -> HTMLResponse:
        html = (STATIC / name).read_text().replace("{{TOKEN}}", tok)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/")
    def root():
        return RedirectResponse("/dashboard" if config_mod.load().configured else "/onboarding")

    @app.get("/onboarding")
    def onboarding():
        return page("onboarding.html")

    # ---------- onboarding API ----------

    @app.get("/api/onboarding/state")
    def state():
        cfg = config_mod.load()
        r = conn.execute("SELECT detected, probes FROM system_profile WHERE id=1").fetchone()
        return {"configured": cfg.configured, "config_path": str(config_mod.config_path()),
                "home": str(Path.home()), "local": cfg.local.model_dump(),
                "claude_enabled": bool(cfg.claude.worker), "budget": cfg.budget.model_dump(),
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
        audit.log(conn, "human:ui", "model_probe", res)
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
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, start_new_session=True)
            audit.log(conn, "human:ui", "ollama_started", {})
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
        audit.log(conn, "human:ui", "ollama_pull", {"model": p.model})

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
        if app.state.daemon:
            app.state.daemon.reload()
        audit.log(conn, "human:ui", "config_written", {"path": str(path), "local_model": cfg.local.model,
                                                       "claude": bool(cfg.claude.worker),
                                                       "scopes": [a.model_dump() for a in cfg.autonomy]})
        return {"saved": str(path)}

    # ---------- dashboard ----------

    from .. import approvals as approvals_mod, killswitch, proposals as proposals_mod, sandbox as sandbox_mod, tasks
    from ..models import cost
    from ..teams import board as board_fn

    @app.get("/dashboard")
    def dashboard():
        if not config_mod.load().configured:
            return RedirectResponse("/onboarding")
        return page("dashboard.html")

    @app.get("/api/status")
    def status():
        cfg = app.state.daemon.cfg if app.state.daemon else config_mod.load()
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM tasks WHERE parent_id IS NULL GROUP BY status").fetchall())
        return {"daemon": bool(app.state.daemon), "killed": killswitch.engaged(),
                "running": len(app.state.daemon.running) if app.state.daemon else 0,
                "local_model": cfg.local.model, "claude_model": cfg.claude.worker or None,
                "spent_today": round(cost.spent_today(conn), 4), "daily_cap": cfg.budget.daily_usd,
                "counts": counts, "approvals": len(approvals_mod.pending(conn)),
                "proposals": len(proposals_mod.pending(conn)), "proactive": cfg.proactive.enabled}

    @app.get("/api/board")
    def board():
        return board_fn(conn)

    @app.get("/api/tasks/{task_id}")
    def task_detail(task_id: str):
        t = tasks.get(conn, task_id)
        if not t:
            raise HTTPException(404, "no such task")
        runs = [dict(r) for r in conn.execute(
            "SELECT id, attempt, provider, model, role, route_reason, status, fail_signal, fail_detail, tainted, steps,"
            " cost_usd, diff, sandbox_ref IS NOT NULL AS has_sandbox, started_at, ended_at FROM runs WHERE task_id=?"
            " ORDER BY started_at", (task_id,))]
        kids = [dict(r) for r in conn.execute("SELECT id, title, status FROM tasks WHERE parent_id=? ORDER BY created_at",
                                              (task_id,))]
        return {"task": t, "runs": runs, "children": kids}

    @app.post("/api/tasks")
    def new_task(b: TaskIn):
        if not b.spec.strip():
            raise HTTPException(400, "describe the task")
        if b.scope and not Path(b.scope).expanduser().is_dir():
            raise HTTPException(400, f"not a folder: {b.scope}")
        tid = tasks.create(conn, b.spec, scope_dir=b.scope or None, tags=b.tags + (["team"] if b.team else []),
                           verify=b.verify or None, pin_local=b.pin_local, source="ui", actor="human:ui")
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
    def apply_diff(task_id: str):
        r = _sandboxed_run(task_id)
        try:
            sandbox_mod.apply(sandbox_mod.Sandbox.from_ref(r["sandbox_ref"]), r["diff"] or "")
        except sandbox_mod.SandboxError as e:
            raise HTTPException(409, str(e))
        audit.log(conn, "human:ui", "diff_applied", {"bytes": len(r["diff"] or "")}, task_id=task_id)
        return {"applied": True}

    @app.post("/api/tasks/{task_id}/discard")
    def discard(task_id: str):
        r = _sandboxed_run(task_id)
        sandbox_mod.Sandbox.from_ref(r["sandbox_ref"]).remove()
        audit.log(conn, "human:ui", "sandbox_discarded", {}, task_id=task_id)
        return {"discarded": True}

    @app.get("/api/approvals")
    def list_approvals():
        return approvals_mod.pending(conn)

    @app.post("/api/approvals/{aid}")
    def decide(aid: str, b: DecideIn):
        try:
            return {"status": approvals_mod.decide(conn, aid, b.approve, "human:ui", b.note)}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/proposals")
    def list_proposals():
        return proposals_mod.pending(conn)

    @app.post("/api/proposals/{pid}")
    def decide_proposal(pid: str, b: DecideIn):
        try:
            if b.approve:
                tid = proposals_mod.accept(conn, pid, "human:ui", b.note)
                if app.state.daemon:
                    app.state.daemon.poke()
                return {"task": tid}
            proposals_mod.reject(conn, pid, "human:ui", b.note)
            return {"rejected": True}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/kill")
    def kill():
        if app.state.daemon:
            took = app.state.daemon.kill("dashboard", actor="human:ui")
        else:
            killswitch.engage("dashboard")
            audit.log(conn, "human:ui", "kill_engaged", {"reason": "dashboard"})
            took = 0.0
        return {"killed": True, "seconds": round(took, 4)}

    @app.post("/api/kill/release")
    def release():
        if app.state.daemon:
            app.state.daemon.release(actor="human:ui")
        else:
            killswitch.release()
            audit.log(conn, "human:ui", "kill_released", {})
        return {"killed": False}

    @app.get("/api/audit")
    def audit_tail(n: int = 40, verify: bool = False):
        ok, bad = audit.verify(conn) if verify else (None, None)  # O(log size): on demand only
        return {"verified": ok, "broken_at": bad,
                "entries": [dict(r) for r in audit.tail(conn, min(max(n, 1), 500))][::-1]}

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
