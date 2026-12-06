"""tandem CLI. argparse, one function per command, no framework."""
from __future__ import annotations

import argparse
from pathlib import Path
import json
import os
import sys

from . import audit, config, db, killswitch, tasks
from .tasks import short


def _conn(cfg=None):
    cfg = cfg or config.load()
    return db.connect(embed_dim=cfg.local.embed_dim)


def _report(conn, tid: str, indent: str = "") -> None:
    t = tasks.get(conn, tid)
    print(f"\n{indent}task {short(tid)}: {t['status']}  {t['title'][:60]}")
    for r in conn.execute("SELECT * FROM runs WHERE task_id=? ORDER BY started_at", (tid,)):
        sig = f" -> {r['fail_signal']}" if r["fail_signal"] else ""
        print(f"{indent}  {r['role']} rung {r['attempt']} {r['provider']}:{r['model']}  {r['status']}{sig}"
              f"  (${r['cost_usd']:.4f})")
        print(f"{indent}     why: {r['route_reason']}")
    for c in conn.execute("SELECT id FROM tasks WHERE parent_id=? ORDER BY created_at", (tid,)):
        _report(conn, c["id"], indent + "    ")
    if t["result"] and not indent:
        print(f"\n{t['result']}")
    diff = conn.execute("SELECT diff FROM runs WHERE task_id=? AND status='succeeded' ORDER BY started_at DESC LIMIT 1",
                        (tid,)).fetchone()
    if diff and diff[0]:
        files = [l[6:] for l in diff[0].splitlines() if l.startswith("+++ b/")]
        print(f"\nchanged in sandbox: {', '.join(files) or '(binary)'}\n  review: tandem diff {short(tid)}"
              f"   apply: tandem apply {short(tid)}   discard: tandem discard {short(tid)}")


def cmd_run(a) -> int:
    import asyncio
    from .agent.loop import Ctx, run_task
    from .models.gateway import Gateway
    cfg = config.load()
    conn = _conn(cfg)
    if not cfg.configured:
        print("Tandem has no local model yet. Run `tandem init` or open the onboarding with `tandem up`.")
        return 1
    from .permissions import no_access
    if why := no_access(cfg, a.scope):
        print(why.replace("under Settings > Folder access", "in the app under Settings > Folder access"))
        return 1
    team = getattr(a, "team", False)
    tid = tasks.create(conn, a.spec, title=a.title, scope_dir=a.scope, tags=a.tag + (["team"] if team else []),
                       verify=a.verify, pin_local=a.pin_local)
    if killswitch.daemon_pid():
        print(f"queued task {short(tid)} (the daemon will pick it up; see tandem status)")
        return 0
    if killswitch.engaged():
        print("kill switch is engaged; release it with: tandem kill --release")
        return 1
    print(f"running task {short(tid)} inline (no daemon running)...")
    try:
        from .teams import run_team
        from .tools.mcp import McpHub
        runner = run_team if team else run_task

        async def main():
            hub = McpHub(cfg.mcp_servers, conn)
            ctx = Ctx(cfg, conn, Gateway(cfg, conn))
            for t in await hub.start():
                ctx.tools.add(t)
            try:
                await killswitch.guard(runner(ctx, tid))
            finally:
                await hub.close()
        asyncio.run(main())
    except killswitch.Killed:
        print("halted by kill switch")
    _report(conn, tid)
    return 0 if tasks.get(conn, tid)["status"] == "done" else 1


def cmd_show(a) -> int:
    conn = _conn()
    _report(conn, tasks.resolve_id(conn, "tasks", a.task))
    return 0


def cmd_status(a) -> int:
    from .models import cost
    cfg = config.load()
    conn = _conn(cfg)
    pid = killswitch.daemon_pid()
    print(f"daemon      {'running (pid %d)' % pid if pid else 'not running'}")
    print(f"kill switch {'ENGAGED' if killswitch.engaged() else 'off'}")
    print(f"local model {cfg.local.model or '(not configured)'}")
    ask = " (asks you first: tandem allow-claude <task>)" if cfg.claude.worker and cfg.claude.ask_first else ""
    print(f"claude      {cfg.claude.worker or 'off (local-only)'}{ask}")
    print(f"spend today ${cost.spent_today(conn):.4f} of ${cfg.budget.daily_usd:.2f}")
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall())
    print("tasks       " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "none"))
    n = conn.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'").fetchone()[0]
    if n:
        print(f"approvals   {n} waiting (tandem approvals)")
    recent = conn.execute("SELECT t.id, t.title, t.status FROM tasks t ORDER BY t.updated_at DESC LIMIT 8").fetchall()
    if recent:
        print("\nrecent")
        for r in recent:
            print(f"  {short(r['id'])}  {r['status']:<16} {r['title'][:60]}")
    return 0


def cmd_kill(a) -> int:
    conn = _conn()
    if a.release:
        killswitch.release()
        audit.log(conn, "human:cli", "kill_released", {})
        print("kill switch released")
    else:
        killswitch.engage(a.reason)
        audit.log(conn, "human:cli", "kill_engaged", {"reason": a.reason})
        print("kill switch ENGAGED - all agents halted. Release with: tandem kill --release")
    return 0


def cmd_audit(a) -> int:
    conn = _conn()
    if a.verify:
        ok, bad = audit.verify(conn)
        print("audit chain ok" if ok else f"audit chain BROKEN at entry {bad}")
        return 0 if ok else 1
    for r in audit.tail(conn, a.n):
        print(f"{r['ts'][:19]} {r['actor']:<16} {r['event']:<18} {short(r['task_id'])} {r['data'][:120]}")
    return 0


def _print_detect(info: dict) -> None:
    hw = info
    g = hw["gpus"][0] if hw["gpus"] else None
    rows = [("System", f"{hw['os']['name']} ({hw['os']['arch']})"),
            ("Processor", f"{hw['cpu']['model']}, {hw['cpu']['threads']} threads"),
            ("Memory", f"{hw['memory']['total_gb']} GB ({hw['memory']['available_gb']} GB free)"),
            ("Graphics", f"{g['name']}, {g['vram_gb']} GB" if g else "none found (CPU only)"),
            ("Disk", f"{hw['disk']['free_gb']} GB free"),
            ("Sandbox", "git " + ("+ podman" if hw["tools"]["podman"] else "+ docker" if hw["tools"]["docker"] else "only (shell needs approval)")),
            ("Claude key", "set" if hw["claude"]["key_present"] else f"${hw['claude']['key_env']} not set (optional)")]
    for rt in hw["runtimes"]:
        if rt["installed"] or rt["running"]:
            rows.append((rt["name"], ("running, " + ", ".join(m["name"] for m in rt["models"]) if rt["running"]
                                      else "installed, not running")))
    for k, v in rows:
        print(f"  {k:<12} {v}")
    rec = hw["recommendations"]
    b = rec["budget"]
    print(f"\n  Fits fast: models up to ~{max(0, b['fast'] - 1):.0f} GB; with offload ~{max(0, b['max'] - 1):.0f} GB")
    print(f"  Recommended: {rec['pick'] or 'nothing fits'}")


def cmd_doctor(a) -> int:
    import asyncio
    from .system import detect
    cfg = config.load()
    _print_detect(asyncio.run(detect.detect(cfg.claude.api_key_env)))
    from . import care
    checks, _ = care.check(cfg)
    print()
    for c in checks:
        print(f"  {'ok ' if c['ok'] else 'FIX'}  {c['title']}: {c['detail']}")
    return 0 if all(c["ok"] for c in checks) else 1


def cmd_backup(a) -> int:
    from . import care
    p = care.backup()
    print(f"Backed up chats, spaces, memory and settings to {p}\nIt holds your saved keys: keep it private.")
    return 0


def cmd_restore(a) -> int:
    from . import care
    try:
        care.stage_restore(Path(a.file).expanduser())
    except ValueError as e:
        print(e)
        return 1
    if killswitch.daemon_pid():
        print("Restore is ready. It takes effect when Tandem next starts: tandem stop, then tandem app.")
        return 0
    if not (old := care.finish_restore()):
        return 1
    print(f"Restored. What it replaced is in {old}.")
    return 0


def cmd_report(a) -> int:
    from . import care
    checks, hw = care.check(config.load())
    p = care.report(checks, hw)
    print(f"Report saved to {p}\nIt has no chats, memory, keys or tokens. Attach it to an issue at "
          "https://github.com/kaorii-ako/Tandem/issues")
    return 0


def cmd_init(a) -> int:
    """Terminal onboarding. Same detection and probe as the web page."""
    import asyncio
    from .system import detect, probe
    from .web.app import SetupIn, LocalIn, ScopeIn, build_config, save_profile
    cfg = config.load()
    print("Reading this machine (nothing leaves it)...\n")
    info = asyncio.run(detect.detect(cfg.claude.api_key_env))
    _print_detect(info)
    running = next((r for r in info["runtimes"] if r["running"] and r["models"]), None)
    rec = info["recommendations"]
    if a.managed or not running:
        return _init_managed(a, cfg, info)
    installed = [m["name"] for m in running["models"]]
    default = rec["pick"] if rec["pick"] in installed else (installed[0] if installed else rec["pick"])
    model = a.model or input(f"\nModel to use [{default}]: ").strip() or default
    if running["name"] == "ollama" and model not in installed:
        print(f"{model} is not installed. Run: ollama pull {model}   then rerun tandem init.")
        return 1
    print(f"\nTesting {model} with real prompts...")
    res = asyncio.run(probe.probe(running["base_url"], model))
    conn = _conn(cfg)
    save_profile(conn, detected=info, probe=res)
    if res["error"]:
        print(f"  failed: {res['error']}")
        return 1
    print(f"  speed {res['tok_s']} tok/s, JSON {res['json_ok']}/{res['json_total']}, tool call "
          f"{'passed' if res['tools_ok'] else 'FAILED (chat only: Claude will take tool tasks)'}")
    embed = rec.get("embed_served") or ""
    dim = asyncio.run(probe.embed_dim(running["base_url"], embed)) if embed else None
    claude = (a.claude if a.claude is not None else
              (input("\nEscalate to Claude when local attempts fail? [y/N]: ").strip().lower() == "y"))
    scopes = [ScopeIn(path=p, level=a.level) for p in a.scope]
    new = build_config(cfg, SetupIn(local=LocalIn(provider=running["name"], base_url=running["base_url"], model=model,
                                                  embed_model=embed,
                                                  embed_dim=dim or rec["embed_dim"]),
                                    claude_enabled=claude, scopes=scopes,
                                    daily_usd=cfg.budget.daily_usd, per_task_usd=cfg.budget.per_task_usd))
    path = config.save(new)
    audit.log(conn, "human:cli", "config_written", {"path": str(path), "local_model": model, "claude": claude})
    print(f"\nWrote {path}\nNext: tandem app")
    return 0


def _init_managed(a, cfg, info) -> int:
    """No server running (or --managed): Tandem installs llama.cpp and a recommended quantized model."""
    import asyncio
    from .system import llamacpp, probe
    from .web.app import ClaudeIn, LocalIn, ScopeIn, SetupIn, build_config, save_profile
    rec = info["recommendations"]
    name = a.model or rec["pick"]
    entry = next((e for e in llamacpp.catalog()["chat"] if e["name"] == name), None)
    if not entry:
        raise SystemExit(f"{name} is not in the catalog (see tandem models)")
    emb = llamacpp.catalog()["embed"][0]
    have = {m["file"] for m in llamacpp.installed_models()}
    todo = [] if llamacpp.server_binary() else [f"llama.cpp ({llamacpp.pick_build(info)['why']})"]
    todo += [f"{e['name']} ({e['size_gb']} GB)" for e in (entry, emb) if e["file"] not in have]
    print(f"\nTandem will run llama.cpp for you with {name}.")
    if todo and not a.yes:
        if input(f"Download {', '.join(todo)}? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
            return 1
    if not llamacpp.server_binary():
        _run_job("installing llama.cpp", lambda j: llamacpp.install(j, info))
    for e in (entry, emb):
        if e["file"] not in have:
            _run_job(f"downloading {e['name']}", lambda j, e=e: llamacpp.download_model(e, j))
    new = cfg.model_copy(deep=True)
    L = new.local
    L.provider, L.managed, L.model, L.gguf = "llamacpp", True, entry["name"], entry["name"]
    L.base_url, L.embed_model, L.embed_gguf = f"http://127.0.0.1:{L.port}/v1", emb["name"], emb["name"]
    L.embed_base_url, L.embed_dim = f"http://127.0.0.1:{L.embed_port}/v1", emb["dim"]
    _run_job(f"starting {name}", lambda j: llamacpp.ensure_running(new, j))
    print(f"Testing {name} with real prompts...")
    res = asyncio.run(probe.probe(L.base_url, L.model))
    save_profile(_conn(cfg), detected=info, probe=res)
    if res["error"]:
        print(f"  failed: {res['error']}")
        return 1
    print(f"  speed {res['tok_s']} tok/s, JSON {res['json_ok']}/{res['json_total']}, tool call "
          f"{'passed' if res['tools_ok'] else 'FAILED (chat only)'}")
    final = build_config(new, SetupIn(
        local=LocalIn(provider="llamacpp", base_url=L.base_url, model=L.model, embed_model=L.embed_model,
                      embed_base_url=L.embed_base_url, embed_dim=L.embed_dim, managed=True, gguf=L.gguf,
                      embed_gguf=L.embed_gguf),
        claude=ClaudeIn(enabled=bool(a.claude), auth=new.claude.auth), scopes=[ScopeIn(path=p, level=a.level) for p in a.scope],
        daily_usd=new.budget.daily_usd, per_task_usd=new.budget.per_task_usd, harness=new.harness.local))
    final.local.ctx = new.local.ctx
    path = config.save(final)
    audit.log(_conn(cfg), "human:cli", "config_written", {"path": str(path), "local_model": name, "managed": True})
    print(f"\nWrote {path}\nNext: tandem app"
          + ("" if a.claude is False else "\nClaude (optional): tandem claude login"))
    return 0


def cmd_up(a) -> int:
    import asyncio
    import uvicorn
    from .daemon import Daemon
    from .web.app import create_app
    cfg = config.load()
    port = a.port or cfg.daemon.port
    from .system.procs import InstanceLock
    lock = InstanceLock(config.home() / "daemon.lock")
    if not lock.acquire():
        print(f"a Tandem daemon is already running (pid {killswitch.daemon_pid() or '?'})")
        return 1
    killswitch.pid_file().unlink(missing_ok=True)
    (config.home() / "daemon.port").write_text(str(port))  # so `tandem stop` finds an `up --port` service
    from . import care
    if old := care.finish_restore():
        print(f"restored a backup; what it replaced is in {old}")
        cfg = config.load()
    conn = _conn(cfg)
    if old:
        audit.log(conn, "human", "restore_done", {"replaced": str(old)})
    from .notify import Notifier
    from .proposals import Proposer
    from .scheduler import Scheduler
    host = "127.0.0.1"
    if cfg.public.enabled:
        from . import auth
        if not auth.any_admin(conn):
            print("public mode is on but there is no admin account. Add one first: tandem user add NAME --admin")
            return 1
        if not cfg.public.hosts:
            print("public mode needs public.hosts: the names people use to reach Tandem (blocks DNS rebinding)")
            return 1
        host = cfg.public.bind
        print(f"public mode: listening on {host}:{port} for {', '.join(cfg.public.hosts)}; sign-in required."
              + ("" if cfg.public.secure_cookies else "  WARNING: secure_cookies is off; use HTTPS in front."))
    daemon = Daemon(cfg, conn)
    from .stocks.desk import Desk
    from .watchdog import Watchdog
    daemon.extras = [Scheduler(daemon).run(), Proposer(daemon).run(), Notifier(daemon).run(), Watchdog(daemon).run(),
                     Desk(daemon).run()]
    app = create_app(conn, daemon=daemon, port=port)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning",
                                           proxy_headers=cfg.public.enabled, forwarded_allow_ips="127.0.0.1"))
    app.state.quit = lambda: setattr(server, "should_exit", True)  # "Quit Tandem" in the app's menu
    from .system.updater import Updater
    daemon.extras.append(Updater(daemon, app.state.quit, port).run())
    opener = f"`tandem app{'' if port == cfg.daemon.port else f' --port {port}'}`"
    print(f"Tandem is running on 127.0.0.1:{port}. Open it with {opener}, or add --link for a browser link."
          "   (Ctrl+C stops; `tandem kill` halts agents)")

    async def main():
        from .system import llamacpp
        from .tools.mcp import McpHub
        hub = McpHub(cfg.mcp_servers, conn)
        stop = asyncio.Event()

        async def boot():  # the window can open while a big model loads (that can take minutes)
            if cfg.local.managed:
                print(f"starting managed llama.cpp with {cfg.local.model}...")
                try:
                    await asyncio.to_thread(llamacpp.ensure_running, cfg)
                except Exception as e:  # keep the app up so the user can fix it
                    print(f"  could not start llama.cpp: {e}")
                    audit.log(conn, "daemon", "llamacpp_failed", {"error": str(e)[:500]})
            if stop.is_set():
                return
            daemon.mcp_tools = await hub.start()
            daemon.build()
            await daemon.run(stop)

        d = asyncio.create_task(boot())
        try:
            await server.serve()
        finally:
            stop.set()
            try:
                await asyncio.wait_for(d, 30)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            await hub.close()
            if cfg.local.managed:
                llamacpp.stop_all(daemon.cfg)
    try:
        asyncio.run(main())
    finally:
        lock.release()
    return 75 if (config.home() / "restore" / "tandem.db").is_file() else 0  # non-zero: the service manager restarts us


def cmd_approvals(a) -> int:
    from . import approvals
    conn = _conn()
    items = approvals.pending(conn)
    if not items:
        print("no pending approvals")
    for x in items:
        flag = "  [requested after reading untrusted content]" if x["tainted"] else ""
        print(f"{short(x['id'])}  {x['tool']:<11} task {short(x['task_id'])} {x['title'][:40]}{flag}")
        print(f"          args: {x['args'][:300]}")
        if x["rationale"]:
            print(f"          agent says (untrusted): {x['rationale'][:200]}")
    return 0


def cmd_decide(a) -> int:
    from . import approvals
    conn = _conn()
    aid = tasks.resolve_id(conn, "approvals", a.id)
    print(approvals.decide(conn, aid, a.cmd == "approve", "human:cli", a.note or ""))
    return 0


def cmd_allow_claude(a) -> int:
    conn = _conn()
    tid = tasks.resolve_id(conn, "tasks", a.task)
    try:
        requeued = tasks.allow_claude(conn, tid, "human:cli")
    except ValueError as e:
        print(e)
        return 1
    print(f"Claude allowed for task {short(tid)}" + (f"; task {short(requeued)} is queued again" if requeued else ""))
    return 0


def cmd_notify(a) -> int:
    import asyncio
    from types import SimpleNamespace
    from .notify import Notifier, channels
    cfg = config.load()
    chans = channels(cfg)
    if a.action == "status" or not chans:
        n = cfg.notify
        print("alerts go to: " + (", ".join(chans) or "nowhere yet"))
        for name, env, extra in (("discord", n.discord_token_env, n.discord_user_id),
                                 ("telegram", n.telegram_token_env, n.telegram_chat_id), ("ntfy", n.ntfy_topic_env, "-")):
            if name not in chans:
                why = "not configured" if not env or not extra else f"${env} is not set"
                print(f"  {name:<9} {why}")
        if not chans:
            print("set notify: in tandem.yaml (see tandem.example.yaml), then: tandem notify test")
        return 0 if a.action == "status" else 1
    conn = _conn(cfg)
    stub = SimpleNamespace(cfg=cfg, conn=conn, poke=lambda: None)

    async def go():
        nt = Notifier(stub)
        try:
            return await nt.send("Tandem test", "If you can read this, alerts work.", "notify")
        finally:
            await nt.http.aclose()
    res = asyncio.run(go())
    for ch, r in res.items():
        print(f"  {ch:<9} {r}")
    return 0 if all(r == "ok" for r in res.values()) else 1


def cmd_stocks(a) -> int:
    import asyncio
    import httpx
    from .stocks import desk, paper
    cfg = config.load()
    conn = _conn(cfg)
    try:
        if a.action == "add":
            for s in a.args:
                print(f"watching {desk.add_symbol(conn, s, 'human:cli')}")
        elif a.action == "remove":
            for s in a.args:
                desk.remove_symbol(conn, s, "human:cli")
                print(f"stopped watching {s.upper()}")
        elif a.action == "alert":
            if len(a.args) != 3:
                print("usage: tandem stocks alert NVDA above 150")
                return 1
            desk.add_alert(conn, a.args[0], a.args[1], float(a.args[2]), "human:cli")
            print(f"alert set: {a.args[0].upper()} {a.args[1]} {a.args[2]}")
        elif a.action == "run":
            async def go():
                async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
                    return await desk.daily(conn, cfg, http, actor="human:cli")
            sm = asyncio.run(go())
            for s, e in (sm.get("errors") or {}).items():
                print(f"  {s}: {e}")
            if not sm.get("ok"):
                print(sm.get("why"))
                return 1
            print(desk.summary_text(sm) if sm.get("new_day") else f"already up to date with {sm['day']}")
        elif a.action == "reset":
            paper.reset(conn, cfg, "human:cli")
            conn.execute("DELETE FROM kv WHERE key=?", (desk.LAST_DAY,))
            print(f"paper account reset to ${cfg.stocks.starting_cash:,.0f}")
        else:
            snap = desk.snapshot(conn, cfg)
            r, st = snap["regime"], snap["stats"]
            print(f"stock desk  {'on' if snap['enabled'] else 'off (stocks: enabled: true)'}   market: {r['label']} ({r['why']})")
            print(f"paper       equity ${st['equity']:,.2f} ({st['return_pct']:+.2f}%), cash ${st['cash']:,.2f},"
                  f" {st['closed']} closed trades" + (f", win rate {st['win_rate']}%, avg {st['avg_r']}R" if st['closed'] else ""))
            print("watchlist   " + (", ".join(snap["watchlist"]) or "empty (tandem stocks add NVDA)"))
            for p in snap["positions"]:
                print(f"  {'short' if p['side'] == 'short' else 'holding'} {p['qty']} {p['symbol']} from {p['entry']:.2f}, stop {p['stop']:.2f}, now {p['last']:.2f}"
                      f" ({p['r_now']:+.1f}R)")
            for row in snap["rows"]:
                tags = "; ".join(("TRADE " if s["trade"] else "") + s["label"] for s in row["setups"])
                rank = row.get("rs_rank")
                print(f"  {row['symbol']:<6} RS {rank if rank is not None else '-':>3}  {'trend' if row.get('trend') else '     '}  {tags}")
            print("Paper trading only. Rules are a rough reading of discretionary styles, not advice.")
    except ValueError as e:
        print(e)
        return 1
    return 0


def cmd_spaces(a) -> int:
    from . import spaces
    conn = _conn()
    items = spaces.list_spaces(conn)
    if not items:
        print("no spaces yet. Try: tandem space add School   then: tandem agent add School --template school_brief")
    for sp in items:
        acc = ", ".join(sp["accounts"]) or "none"
        alerts = ", ".join(sp["alert_events"]) or "default"
        print(f"{sp['name']}  ({short(sp['id'])})  accounts: {acc}  alerts: {alerts}" +
              (f"  folder: {sp['scope_dir']}" if sp["scope_dir"] else ""))
        for ag in sp["agents"]:
            state = "on " if ag["enabled"] else "off"
            when = ag["schedule"] or "manual"
            print(f"  {state} {short(ag['id'])}  {ag['name']:<26} {when:<16} {'private' if ag['pin_local'] else ''}")
    return 0


def cmd_space(a) -> int:
    from . import spaces
    conn = _conn()
    try:
        if a.action == "add":
            sid = spaces.create_space(conn, a.name, "human:cli", description=a.description or "", scope_dir=a.scope,
                                      accounts=a.account, alert_events=a.alert)
            print(f"space {a.name} created ({short(sid)})")
        else:
            sp = spaces.get_space(conn, a.name)
            if not sp:
                print(f"no space {a.name}")
                return 1
            spaces.archive_space(conn, sp["id"], "human:cli")
            print(f"space {sp['name']} archived; its agents are off")
    except ValueError as e:
        print(e)
        return 1
    return 0


def cmd_agent(a) -> int:
    from . import spaces
    conn = _conn()
    if a.action == "templates":
        for k, t in spaces.TEMPLATES.items():
            when = t["schedule"] or ("after each stock desk run" if k == "stocks_screener" else "manual")
            print(f"{k:<16} {t['name']}  (space {t['space']}, {when})\n{'':<17}tools: {', '.join(t['tools'])}")
        return 0
    try:
        if a.action == "add":
            sp = spaces.get_space(conn, a.ref)
            if not sp:
                print(f"no space {a.ref}")
                return 1
            aid = spaces.create_agent(conn, sp["id"], "human:cli", template=a.template or "", name=a.name or "",
                                      instructions=a.instructions or "", schedule=a.schedule,
                                      tools=a.tool or None, pin_local=True if a.private else None)
            print(f"agent {short(aid)} added to {sp['name']}  (run it now: tandem agent run {short(aid)})")
            return 0
        ag = spaces.get_agent(conn, a.ref)
        if not ag:
            print(f"no agent {a.ref}")
            return 1
        if a.action == "run":
            tid = spaces.run_agent(conn, ag["id"], "human:cli")
            print(f"task {short(tid)} queued" + ("" if killswitch.daemon_pid() else " (start the daemon with tandem up)"))
        elif a.action in ("enable", "disable"):
            spaces.update_agent(conn, ag["id"], "human:cli", enabled=a.action == "enable")
            print(f"{ag['name']} {a.action}d")
        elif a.action == "remove":
            spaces.delete_agent(conn, ag["id"], "human:cli")
            print(f"{ag['name']} removed")
    except ValueError as e:
        print(e)
        return 1
    return 0


def cmd_connect(a) -> int:
    from . import connectors
    cfg = config.load()
    if a.action == "google":
        try:
            print("Opening Google sign-in in your browser (read-only Gmail, Calendar, Drive, Classroom; plus send for")
            print("drafts you approve). Waiting up to 5 minutes...")
            r = connectors.google_login(cfg, open_browser=not a.no_browser)
        except ValueError as e:
            print(e)
            return 1
        audit.log(_conn(cfg), "human:cli", "connector_connected", {"account": "google"})
        print("Google connected." if r["connected"] else "not connected")
        return 0
    for name, st in connectors.status(cfg).items():
        print(f"{name:<9} {'connected' if st['connected'] else 'not connected: ' + st['how']}")
    return 0


def cmd_user(a) -> int:
    import getpass
    from . import auth
    conn = _conn()
    try:
        if a.action == "list":
            if not auth.list_users(conn):
                print("no users yet (only public mode uses them): tandem user add NAME --admin")
            for u in auth.list_users(conn):
                flags = ", ".join(x for x in ("admin" if u["is_admin"] else "", "disabled" if u["disabled"] else "") if x)
                print(f"{u['username']:<20} {flags}")
            return 0
        if not a.name:
            print("which user?")
            return 1
        if a.action == "disable":
            auth.disable_user(conn, a.name, "human:cli")
            print(f"{a.name} disabled and signed out")
            return 0
        if a.password_stdin:
            pw = sys.stdin.readline().rstrip("\n")
        else:
            pw = getpass.getpass(f"password for {a.name}: ")
        if not a.password_stdin and getpass.getpass("again: ") != pw:
            print("passwords don't match")
            return 1
        if a.action == "add":
            auth.create_user(conn, a.name, pw, admin=a.admin)
            print(f"user {a.name} added" + (" (admin)" if a.admin else ""))
        else:
            auth.set_password(conn, a.name, pw, "human:cli")
            print(f"password changed; {a.name} is signed out everywhere")
    except ValueError as e:
        print(e)
        return 1
    return 0


def cmd_secret(a) -> int:
    import getpass
    from . import vault
    try:
        if a.action == "list":
            names = vault.stored_names()
            print("\n".join(names) if names else "no secrets stored (tandem secret set NAME)")
        elif a.action == "set":
            value = sys.stdin.readline().rstrip("\n") if a.stdin else getpass.getpass(f"value for {a.name}: ")
            vault.set_secret(a.name, value)
            audit.log(_conn(), "human:cli", "secret_saved", {"name": a.name})
            print(f"{a.name} saved (encrypted); Tandem loads it at start")
        else:
            vault.delete_secret(a.name)
            audit.log(_conn(), "human:cli", "secret_deleted", {"name": a.name})
            print(f"{a.name} deleted")
    except ValueError as e:
        print(e)
        return 1
    return 0


def _last_diff(conn, task_ref):
    tid = tasks.resolve_id(conn, "tasks", task_ref)
    r = conn.execute("SELECT diff, sandbox_ref FROM runs WHERE task_id=? AND sandbox_ref IS NOT NULL"
                     " ORDER BY (status='succeeded') DESC, started_at DESC LIMIT 1", (tid,)).fetchone()
    if not r:
        raise SystemExit("no runs with a sandbox for that task")
    return tid, r["diff"] or "", r["sandbox_ref"]


def cmd_diff(a) -> int:
    _, diff, _ = _last_diff(_conn(), a.task)
    print(diff or "(no changes)")
    return 0


def cmd_apply(a) -> int:
    from . import criteria, sandbox
    conn = _conn()
    tid, diff, ref = _last_diff(conn, a.task)
    failed = [c["text"] for c in criteria.load(tasks.get(conn, tid))
              if c.get("kind") == "command" and c.get("status") == "failed"]
    if failed and not getattr(a, "force", False):  # same rule as the app: a failed done-when check needs --force
        raise SystemExit(f"a done-when command failed ({failed[0][:80]}); review it, then tandem apply --force")
    sandbox.apply(sandbox.Sandbox.from_ref(ref), diff)
    audit.log(conn, "human:cli", "diff_applied", {"bytes": len(diff)}, task_id=tid)
    if failed:
        audit.log(conn, "human:cli", "applied_despite_failed_criteria", {"failed": failed[:5]}, task_id=tid)
    print("applied" if diff.strip() else "nothing to apply")
    return 0


def cmd_discard(a) -> int:
    from . import sandbox
    conn = _conn()
    tid, _, ref = _last_diff(conn, a.task)
    sandbox.Sandbox.from_ref(ref).remove()
    audit.log(conn, "human:cli", "sandbox_discarded", {}, task_id=tid)
    print("sandbox discarded")
    return 0


def cmd_memory(a) -> int:
    import asyncio
    from .memory.consolidate import consolidate
    from .memory.store import Memory, render
    from .models.gateway import Gateway
    cfg = config.load()
    conn = _conn(cfg)
    gw = Gateway(cfg, conn)
    mem = Memory(conn, gw)
    if a.action == "add":
        kind = "procedural" if a.procedural else "semantic"
        mid = asyncio.run(mem.add(kind, a.text, "user", "cli", untrusted=False, private=a.private, actor="human:cli"))
        print(f"remembered {short(mid)} ({kind})")
    elif a.action == "search":
        print(render(asyncio.run(mem.search(a.text, k=10))))
    elif a.action == "consolidate":
        print(asyncio.run(consolidate(conn, cfg, gw)))
    return 0


def cmd_proposals(a) -> int:
    from . import proposals
    conn = _conn()
    if a.cmd == "proposals":
        items = proposals.pending(conn)
        if not items:
            print("no pending proposals")
        for p in items:
            print(f"{short(p['id'])}  [{p['max_level']}] {p['title']}\n          why: {p['why']}\n          in: {p['scope_dir'] or '-'}")
        return 0
    pid = tasks.resolve_id(conn, "proposals", a.id)
    if a.cmd == "accept":
        print(f"accepted; task {short(proposals.accept(conn, pid, 'human:cli', a.feedback or ''))} queued")
    else:
        proposals.reject(conn, pid, "human:cli", a.feedback or "")
        print("declined; the feedback shapes future proposals")
    return 0


def cmd_team(a) -> int:
    a.team = True
    return cmd_run(a)


def cmd_board(a) -> int:
    from .teams import board
    cols = board(_conn())
    for name, items in cols.items():
        if not items:
            continue
        print(f"\n{name.upper().replace('_', ' ')} ({len(items)})")
        for t in items[:15]:
            child = "  └ " if t["parent_id"] else "  "
            print(f"{child}{short(t['id'])}  {t['title'][:70]}  [{t['source']}]")
    return 0


def _run_job(title: str, fn) -> dict:
    """Run a background-job function in the foreground with a progress line."""
    import threading
    import time
    from .system.jobs import Job
    job = Job("cli", "cli", title)
    out: dict = {}

    def target():
        try:
            out["result"] = fn(job)
        except Exception as e:
            out["error"] = e
    t = threading.Thread(target=target, daemon=True)
    t.start()
    while t.is_alive():
        if job.total:
            pct = job.done * 100 // max(job.total, 1)
            line = f"{title}: {pct:3d}%  {job.done / 1e9:.2f} of {job.total / 1e9:.2f} GB"
        else:
            line = f"{title}: {job.message[:70]}"
        print("\r" + line.ljust(90), end="", flush=True)
        time.sleep(0.5)
    print()
    if "error" in out:
        raise SystemExit(f"{title} failed: {out['error']}")
    return out.get("result") or {}


def cmd_models(a) -> int:
    import asyncio
    from .system import detect, llamacpp
    info = asyncio.run(detect.detect())
    rec = info["recommendations"]
    if a.action == "pull":
        entry = next((e for e in llamacpp.catalog()["chat"] + llamacpp.catalog()["embed"] if e["name"] == a.name), None)
        if not entry:
            raise SystemExit(f"{a.name} is not in the catalog (tandem models)")
        if a.ollama:
            import subprocess
            return subprocess.call(["ollama", "pull", f"hf.co/{entry['repo']}:{entry.get('quant', 'Q8_0')}"])
        r = _run_job(f"downloading {entry['name']}", lambda j: llamacpp.download_model(entry, j))
        print(f"saved {r['path']}")
        return 0
    label = {"fast": "fast (all on GPU)", "moe": "good (MoE experts in RAM)", "offload": "slow (split GPU/CPU)",
             "cpu": "CPU only", "too_big": "too big", "unknown": "?"}
    print(f"sized for {rec['budget']['where']}\n")
    for r in rec["chat"]:
        mark = "*" if r["name"] == rec["pick"] else " "
        inst = "installed" if r["installed"] else ""
        print(f" {mark} {r['name']:<22} {r.get('params') or '':<9} {str(r.get('size_gb') or ''):>5} GB  "
              f"{label[r['fit']]:<27} {inst}")
    print("\n * recommended.  Download: tandem models pull <name>   (or --ollama to pull into Ollama)")
    return 0


def cmd_llama(a) -> int:
    from .system import llamacpp
    cfg = config.load()
    if a.action == "install":
        print(llamacpp.pick_build()["why"])
        r = _run_job("installing llama.cpp", lambda j: llamacpp.install(j))
        print(f"installed {r['binary']}\n{'GPU visible' if r['gpu_visible'] else 'no GPU visible: CPU only'}")
    elif a.action == "start":
        if a.name:
            cfg.local.model = cfg.local.gguf = a.name
        _run_job(f"starting {cfg.local.model}", lambda j: llamacpp.ensure_running(cfg, j))
        print(f"serving {cfg.local.model} at http://127.0.0.1:{cfg.local.port}/v1")
    elif a.action == "stop":
        llamacpp.stop_all(cfg)
        print("stopped")
    else:
        b = llamacpp.server_binary()
        print(f"llama.cpp  {b or 'not installed (tandem llama install)'}")
        for m in llamacpp.installed_models():
            print(f"  model    {m['file']} ({m['size_gb']} GB)")
        for port in (cfg.local.port, cfg.local.embed_port):
            print(f"  :{port}    {'running' if llamacpp.running_pid(port) else 'stopped'}")
        if b:
            print(llamacpp.devices(b).strip())
    return 0


def cmd_claude(a) -> int:
    import asyncio
    from .system import claude_auth
    cfg = config.load()
    if cfg.claude.backend == "claude_code":
        from .models import claude_code
        if a.action == "status":
            print(json.dumps(claude_code.status(cfg.claude), indent=2))
            return 0
        if a.action == "login":
            print("Tandem does not manage Claude Code sign-in. Install and sign in with the official `claude` CLI.")
            return 0
        if not a.confirm_real_request:
            print("No request sent. Repeat with --confirm-real-request to make a real CLI request.")
            return 2
        result = asyncio.run(claude_code.verify_cli(cfg, _conn(cfg), "human:cli"))
        print("Claude Code reachable" if result["ok"] else f"Claude Code check failed: {result['error']}")
        return 0 if result["ok"] else 1
    if a.action == "login":
        kind = "google" if a.google else "account"
        if kind == "account":
            print("Opening your browser to sign in to your Anthropic account (Continue with Google works).")
        else:
            print("Opening your browser to sign in to Google Cloud.")
        r = _run_job("waiting for sign-in", lambda j: claude_auth.login(kind, j, cfg.claude.profile))
        if r.get("url"):
            print(f"if no browser opened, visit: {r['url']}")
        new = cfg.model_copy(deep=True)
        if kind == "account":
            new.claude.auth = "account"
        elif new.claude.auth not in ("google_cloud", "vertex"):
            new.claude.auth = "google_cloud"
        if new.claude.auth != cfg.claude.auth:
            config.save(new)
            print(f"tandem.yaml: claude.auth = {new.claude.auth}")
        cfg = new
    if a.action in ("login", "verify"):
        r = asyncio.run(claude_auth.verify(cfg))
        print("Claude reachable" + (f": {', '.join(r['models'][:3])}" if r["ok"] else f" - NO: {r['error']}"))
        return 0 if r["ok"] else 1
    print(json.dumps(claude_auth.status(cfg), indent=2))
    return 0


def cmd_harness(a) -> int:
    from .agent import harness
    cfg = config.load()
    if a.action == "setup":
        if a.name != "pi":
            raise SystemExit("only pi has an isolated container build; opencode runs on the host with approval")
        _run_job("building the pi container", lambda j: harness.build_pi_image(cfg, j))
        print(f"built {cfg.harness.pi_image}. Use it with harness: {{local: pi}} in tandem.yaml")
        return 0
    for name, v in harness.available(cfg).items():
        cur = "  <- in use" if cfg.harness.local == name else ""
        print(f"{name:<9} {'installed' if v['installed'] else 'missing':<10} {v['note']}{cur}")
    return 0


def cmd_service(a) -> int:
    from .system import service
    if a.action == "install":
        print(service.install())
    elif a.action == "uninstall":
        print(service.uninstall())
    else:
        print(service.status())
    return 0


def cmd_app(a) -> int:
    from .system import desktop
    cfg = config.load()
    port = a.port or cfg.daemon.port
    appimage = os.environ.get("APPIMAGE")
    if appimage and not a.install:  # first run of a downloaded AppImage: put Tandem in the app menu, no terminal
        entry = Path("~/.local/share/applications/tandem.desktop").expanduser()
        if not entry.exists() or appimage not in entry.read_text(errors="replace"):
            try:
                print(desktop.install_launcher())
            except OSError as e:
                print(f"couldn't add Tandem to the app menu: {e}")
    if a.install:
        print(desktop.install_launcher())
        if not a.open:
            return 0
    if not desktop.ensure_daemon(port):
        print(f"Tandem didn't start; see {config.home() / 'tandem.log'}")
        return 1
    if os.environ.get("TANDEM_NO_WINDOW"):  # smoke tests: start the service the way the launcher does, no window
        print(desktop.daemon_url(port))
        return 0
    link = desktop.signed_url(port, "/app" if cfg.configured else "/onboarding")
    if a.link:
        print(f"{link}\n(works once, for 2 minutes)")
        return 0
    print(desktop.open_window(link))
    return 0


def cmd_window(a) -> int:
    """Tandem's own app window (normally started by `tandem app`, not by hand)."""
    from .system import desktop, window
    if not window.available():
        print("The built-in window needs PySide6 with QtWebEngine (it ships in the packaged app). "
              "From source: uv pip install -e '.[desktop]'")
        return 1
    port = a.port or config.load().daemon.port
    if a.url:
        port = int(a.url.rsplit(":", 1)[1].split("/")[0])
    if not a.selftest and not desktop.ensure_daemon(port):
        print(f"Tandem didn't start; see {config.home() / 'tandem.log'}")
        return 1
    url = a.url or desktop.signed_url(port, "/app")
    if a.selftest and url.startswith(desktop.daemon_url(port)) and "/open?" not in url:
        url = desktop.signed_url(port, url[len(desktop.daemon_url(port)):] or "/")
    return window.run(url, selftest=a.selftest)


def cmd_selftest(a) -> int:
    """For packaged builds: are the bundled files there, and does the sqlite-vec extension load?"""
    import json
    import tempfile
    from . import resources
    from .db import connect
    with tempfile.TemporaryDirectory() as d:
        conn = connect(Path(d) / "selftest.db", embed_dim=4)
        vec = bool(conn.has_vec)
        vec_version = conn.execute("SELECT vec_version()").fetchone()[0] if vec else None
        conn.close()
    migrated = None
    if a.db:  # the updater's check: this version opens (and migrates) a copy of the real database
        try:
            c = connect(a.db)
            migrated = c.execute("PRAGMA user_version").fetchone()[0]
            c.execute("SELECT COUNT(*) FROM tasks").fetchone()
            c.close()
        except Exception as e:
            print(json.dumps({"version": resources.version(), "db_error": str(e)[:500]}))
            return 1
    files = {f: resources.path(*f.split("/")).exists() for f in
             ("web/static/app.html", "web/static/app.js", "web/static/fonts/atkinson-next-latin.woff2", "schema.sql",
              "system/catalog.yaml", "agent/pi.Containerfile")}
    out = {"version": resources.version(), "frozen": resources.frozen(), "sqlite_vec": vec, "vec_version": vec_version,
           "files": files, "home": str(config.home()), "db_format": migrated}
    print(json.dumps(out, indent=2))
    return 0 if vec and all(files.values()) else 1


def cmd_update(a) -> int:
    """Check GitHub for a newer Tandem; install it (or hand it to the running service, which waits for idle)."""
    from .system import desktop, updater as up
    port = a.port or _running_port() or config.load().daemon.port
    try:
        if a.finish:
            return 0 if up.finish(a.pid, port) else 1
        if a.rollback:
            if up.state().get("pending") or not up.view()["can_rollback"]:
                print("there is no earlier version to go back to (Tandem keeps one, after an update)")
                return 1
            running = desktop.up(port)
            if running:
                up._stop_service(port)
            ok = up.rollback(why="you asked")
            print(up.state().get("last_error"))
            if running and ok and up.kind() == "appimage":
                import subprocess
                subprocess.Popen([os.environ["APPIMAGE"], "up", "--port", str(port)], **up._detached())
            elif running:
                print("start it again with `tandem app`")
            return 0 if ok else 1
        s = up.check()
    except up.UpdateError as e:
        print(e)
        return 1
    if s.get("error"):
        print(s["error"])
        return 1
    if not s.get("available"):
        print(f"Tandem {resources_version()} is the newest version")
        return 0
    print(f"Tandem {s['available']} is available (you have {resources_version()})")
    if a.check:
        return 0
    if not s.get("installable"):
        print("this copy can't update itself: " + {"source": "it runs from source; use git pull",
                                                   "flatpak": "use your software store or `flatpak update`"}.get(
            up.kind(), f"download it from https://github.com/{up.REPOSITORY}/releases/latest"))
        return 0
    if desktop.up(port):
        import httpx
        r = httpx.post(desktop.daemon_url(port) + "/api/update/install", json={"when": "now"},
                       headers={"X-Tandem-Token": desktop._token()}, timeout=10)
        print("Tandem will install it as soon as no agent is running" if r.status_code == 200 else r.text[:300])
        return 0 if r.status_code == 200 else 1
    try:
        up.download()
        pending = up.prepare(port)
        finisher = up.swap(pending)
    except up.UpdateError as e:
        print(e)
        return 1
    if finisher:
        import subprocess
        subprocess.Popen(finisher, **up._detached())
    print(f"installing Tandem {s['available']}; it will start again by itself")
    return 0


def resources_version() -> str:
    from . import resources
    return resources.version()


def _running_port() -> int | None:
    try:
        return int((config.home() / "daemon.port").read_text())
    except (OSError, ValueError):
        return None


def cmd_stop(a) -> int:
    """Quit the background service cleanly (what "Quit Tandem" in the app's menu does)."""
    import httpx
    cfg = config.load()
    try:
        running = int((config.home() / "daemon.port").read_text())
    except (OSError, ValueError):
        running = None
    port = a.port or running or cfg.daemon.port
    tok = config.home() / "token"
    if not tok.exists():
        print("Tandem is not running")
        return 0
    try:
        r = httpx.post(f"http://127.0.0.1:{port}/api/quit", headers={"X-Tandem-Token": tok.read_text().strip()},
                       json={}, timeout=5)
    except httpx.HTTPError:
        print("Tandem is not running")
        return 0
    print("Tandem is stopping" if r.status_code == 200 else f"could not stop it: {r.status_code} {r.text[:200]}")
    return 0 if r.status_code == 200 else 1


def build_parser() -> argparse.ArgumentParser:
    from . import resources
    p = argparse.ArgumentParser(prog="tandem", description="Local models do the legwork. Claude steps in when it matters.")
    p.add_argument("--version", action="version", version=f"tandem {resources.version()}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("window", help="Tandem's own app window (what `tandem app` opens)")
    s.add_argument("url", nargs="?", help="page to open (default: the app)")
    s.add_argument("--port", type=int)
    s.add_argument("--selftest", action="store_true", help="load the page, save a screenshot, exit (packaging checks)")
    s.set_defaults(fn=cmd_window)

    s = sub.add_parser("selftest", help="check a packaged build: bundled files and the sqlite-vec extension")
    s.add_argument("--db", type=Path, help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("update", help="check for a new version of Tandem and install it")
    s.add_argument("--check", action="store_true", help="only check, don't install")
    s.add_argument("--rollback", action="store_true", help="go back to the version before the last update")
    s.add_argument("--finish", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--pid", type=int, help=argparse.SUPPRESS)
    s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("stop", help="quit the background service cleanly (agents stop; sandboxes are kept)")
    s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_stop)

    s = sub.add_parser("run", help="run a task")
    s.add_argument("spec")
    s.add_argument("--title")
    s.add_argument("--scope", help="directory the task works in")
    s.add_argument("--tag", action="append", default=[])
    s.add_argument("--verify", help="command that must exit 0 for success, e.g. 'pytest -q'")
    s.add_argument("--pin-local", action="store_true", help="never send anything from this task to Claude")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("team", help="plan a bigger task, then run its steps one by one")
    s.add_argument("spec")
    s.add_argument("--title")
    s.add_argument("--scope")
    s.add_argument("--tag", action="append", default=[])
    s.add_argument("--verify", help="command that must pass after the last step")
    s.add_argument("--pin-local", action="store_true")
    s.set_defaults(fn=cmd_team)

    s = sub.add_parser("board", help="the task board")
    s.set_defaults(fn=cmd_board)

    s = sub.add_parser("show", help="show a task's runs, routing reasons and result")
    s.add_argument("task")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("status", help="daemon, kill switch, tasks, spend")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("kill", help="halt all agents now")
    s.add_argument("--release", action="store_true")
    s.add_argument("--reason", default="")
    s.set_defaults(fn=cmd_kill)

    s = sub.add_parser("init", help="set up a local model from the terminal")
    s.add_argument("--model")
    s.add_argument("--scope", action="append", default=[], help="folder to grant (repeatable)")
    s.add_argument("--level", default="L1", choices=["L0", "L1"])
    s.add_argument("--managed", action="store_true", help="let Tandem install and run llama.cpp")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask before downloading")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--claude", dest="claude", action="store_true", default=None)
    g.add_argument("--local-only", dest="claude", action="store_false")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("doctor", help="show what Tandem detects on this machine and what needs fixing")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("backup", help="save chats, spaces, memory and settings to a zip (not models)")
    s.set_defaults(fn=cmd_backup)

    s = sub.add_parser("restore", help="put a backup zip back (takes effect at the next start)")
    s.add_argument("file")
    s.set_defaults(fn=cmd_restore)

    s = sub.add_parser("report", help="make a zip for a bug report: version, system, checks, logs; no secrets")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("up", help="start the daemon and dashboard")
    s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_up)

    s = sub.add_parser("approvals", help="list actions waiting for your approval")
    s.set_defaults(fn=cmd_approvals)
    for name in ("approve", "reject"):
        s = sub.add_parser(name, help=f"{name} a pending action")
        s.add_argument("id")
        s.add_argument("--note")
        s.set_defaults(fn=cmd_decide)

    s = sub.add_parser("notify", help="alerts by Discord, Telegram or ntfy: check or send a test")
    s.add_argument("action", choices=["status", "test"])
    s.set_defaults(fn=cmd_notify)

    s = sub.add_parser("stocks", help="watchlist, alerts and the paper-trading desk (no real money)")
    s.add_argument("action", nargs="?", default="status", choices=["status", "add", "remove", "alert", "run", "reset"])
    s.add_argument("args", nargs="*")
    s.set_defaults(fn=cmd_stocks)

    s = sub.add_parser("spaces", help="list spaces and their agents")
    s.set_defaults(fn=cmd_spaces)

    s = sub.add_parser("space", help="add or archive a space (School, Dev, Life, Stocks...)")
    s.add_argument("action", choices=["add", "archive"])
    s.add_argument("name")
    s.add_argument("--description")
    s.add_argument("--scope", help="folder the space's tasks work in")
    s.add_argument("--account", action="append", default=[], help="github|google|linear|notion|composio (repeatable)")
    s.add_argument("--alert", action="append", default=[], help="alert events for this space (repeatable)")
    s.set_defaults(fn=cmd_space)

    s = sub.add_parser("agent", help="agents in a space: templates, add, run, enable, disable, remove")
    s.add_argument("action", choices=["templates", "add", "run", "enable", "disable", "remove"])
    s.add_argument("ref", nargs="?", default="", help="space (for add) or agent id")
    s.add_argument("--template")
    s.add_argument("--name")
    s.add_argument("--instructions")
    s.add_argument("--schedule", help="cron, e.g. '30 6 * * 1-5' ('' for manual only)")
    s.add_argument("--tool", action="append", default=[], help="allowed tool (repeatable; default: the template's)")
    s.add_argument("--private", action="store_true", help="pinned local: never sent to Claude")
    s.set_defaults(fn=cmd_agent)

    s = sub.add_parser("connect", help="connected accounts: status, or sign in to Google")
    s.add_argument("action", nargs="?", default="status", choices=["status", "google"])
    s.add_argument("--no-browser", action="store_true", help="print the sign-in link instead of opening it")
    s.set_defaults(fn=cmd_connect)

    s = sub.add_parser("user", help="accounts for public mode: list, add, passwd, disable")
    s.add_argument("action", choices=["list", "add", "passwd", "disable"])
    s.add_argument("name", nargs="?")
    s.add_argument("--admin", action="store_true", help="with add: can run models, settings, accounts and Claude")
    s.add_argument("--password-stdin", action="store_true", help="read the password from stdin (scripts)")
    s.set_defaults(fn=cmd_user)

    s = sub.add_parser("secret", help="encrypted store for the tokens your config names (bots, API keys)")
    s.add_argument("action", choices=["list", "set", "delete"])
    s.add_argument("name", nargs="?", default="")
    s.add_argument("--stdin", action="store_true", help="read the value from stdin")
    s.set_defaults(fn=cmd_secret)

    s = sub.add_parser("allow-claude", help="say yes to Claude for one task (Claude is never used without it)")
    s.add_argument("task")
    s.set_defaults(fn=cmd_allow_claude)

    for name, fn, h in (("diff", cmd_diff, "show a task's sandbox diff"),
                        ("apply", cmd_apply, "apply a task's reviewed diff to the real folder"),
                        ("discard", cmd_discard, "delete a task's sandbox")):
        s = sub.add_parser(name, help=h)
        s.add_argument("task")
        if name == "apply":
            s.add_argument("--force", action="store_true", help="apply even though a done-when command failed")
        s.set_defaults(fn=fn)

    s = sub.add_parser("proposals", help="tasks the idle loop suggests")
    s.set_defaults(fn=cmd_proposals)
    for name in ("accept", "decline"):
        s = sub.add_parser(name, help=f"{name} a proposal")
        s.add_argument("id")
        s.add_argument("--feedback")
        s.set_defaults(fn=cmd_proposals)

    s = sub.add_parser("memory", help="add, search or consolidate long-term memory")
    s.add_argument("action", choices=["add", "search", "consolidate"])
    s.add_argument("text", nargs="?", default="")
    s.add_argument("--procedural", action="store_true", help="a standing instruction agents follow (trusted)")
    s.add_argument("--private", action="store_true", help="never sent to Claude")
    s.set_defaults(fn=cmd_memory)

    s = sub.add_parser("app", help="open Tandem in its own window (starts it in the background if needed)")
    s.add_argument("--install", action="store_true", help="add Tandem to your application menu")
    s.add_argument("--open", action="store_true", help="with --install: also open the window")
    s.add_argument("--link", action="store_true", help="print a one-time link to open Tandem in any browser")
    s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_app)

    s = sub.add_parser("models", help="recommended quantized models for this machine")
    s.add_argument("action", nargs="?", default="list", choices=["list", "pull"])
    s.add_argument("name", nargs="?")
    s.add_argument("--ollama", action="store_true", help="pull into Ollama instead of Tandem's llama.cpp")
    s.set_defaults(fn=cmd_models)

    s = sub.add_parser("llama", help="Tandem-managed llama.cpp")
    s.add_argument("action", choices=["install", "start", "stop", "status"])
    s.add_argument("name", nargs="?", help="catalog model to serve (start)")
    s.set_defaults(fn=cmd_llama)

    s = sub.add_parser("claude", help="sign in to Claude (Anthropic account, Google Cloud) or check it")
    s.add_argument("action", choices=["login", "status", "verify"])
    s.add_argument("--google", action="store_true", help="sign in with Google for Claude on Google Cloud / Vertex")
    s.add_argument("--confirm-real-request", action="store_true",
                   help="with Claude Code verify, explicitly allow one real CLI request")
    s.set_defaults(fn=cmd_claude)

    s = sub.add_parser("harness", help="external agent harnesses (pi, opencode)")
    s.add_argument("action", choices=["status", "setup"])
    s.add_argument("name", nargs="?", default="pi")
    s.set_defaults(fn=cmd_harness)

    s = sub.add_parser("service", help="run Tandem in the background at login (systemd / launchd)")
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.set_defaults(fn=cmd_service)

    s = sub.add_parser("audit", help="show or verify the audit log")
    s.add_argument("-n", type=int, default=20)
    s.add_argument("--verify", action="store_true")
    s.set_defaults(fn=cmd_audit)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return _main(a)
    except config.Problem as e:
        print(f"tandem: {e}", file=sys.stderr)
        return 2


def _main(a) -> int:
    from .vault import load_into_env
    cfg = config.load()
    excluded = set()
    if cfg.claude.backend == "claude_code":
        excluded = {cfg.claude.api_key_env, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                    "CLAUDE_CODE_OAUTH_TOKEN"}
    load_into_env(exclude=excluded)  # secrets saved in the app or with `tandem secret set`
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
