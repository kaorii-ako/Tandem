"""Dev only (not shipped): run Tandem's app on a scratch home with a fake model and realistic seeded data.

    .venv/bin/python scripts/demo_server.py --home /tmp/tandem-demo --port 7799 [--no-connectors] [--public]

Seeds three spaces (Life, Dev, Stocks) with chats, a finished task with a diff and "done when" lines, a failed
attempt whose command criterion failed, an approval, a task held for Claude, an idea, an agent report, synthetic
stock bars and paper trades. Connected accounts answer with canned text unless --no-connectors is given, so the
Today card can be checked both ways. Nothing here touches the network.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def args():
    p = argparse.ArgumentParser()
    p.add_argument("--home", required=True)
    p.add_argument("--port", type=int, default=7799)
    p.add_argument("--no-connectors", action="store_true")
    p.add_argument("--public", action="store_true", help="public mode with users admin/alice (password: correct horse battery)")
    p.add_argument("--fresh", action="store_true", help="unconfigured: opens onboarding")
    return p.parse_args()


def bars(n=260, start=100.0, step=0.004, rng=0.035, wiggle=0.0):
    out, d, c, i = [], date(2025, 11, 3), start, 0
    import math
    while len(out) < n:
        if d.weekday() < 5:
            o = c
            c = c * (1 + step + wiggle * math.sin(i / 6.0))
            out.append({"day": d.isoformat(), "open": o, "high": max(o, c) * (1 + rng / 2), "low": min(o, c) * (1 - rng / 2),
                        "close": c, "volume": 1e6 + 2e5 * math.cos(i / 4.0)})
            i += 1
        d += timedelta(days=1)
    return out


def main():
    a = args()
    home = Path(a.home)
    if home.exists():
        shutil.rmtree(home)
    home.mkdir(parents=True)
    os.environ["TANDEM_HOME"] = str(home)
    os.environ.pop("TANDEM_CONFIG", None)
    for k in ("ANTHROPIC_API_KEY", "GITHUB_TOKEN", "LINEAR_API_KEY", "NOTION_TOKEN", "COMPOSIO_API_KEY"):
        os.environ.pop(k, None)
    sys.path.insert(0, str(ROOT))
    from tandem import approvals, auth, config, connectors, db, playbooks, spaces, tasks, threads
    from tandem.agent.loop import start_run, end_run
    from tandem.config import AutonomyRule, Price
    from tandem.daemon import Daemon
    from tandem.models import fake
    from tandem.router import Route
    from tandem.stocks import data, desk
    from tandem.web.app import create_app

    cfg = config.Config()
    repo = home / "projects" / "tandem-cli"
    if not a.fresh:
        cfg.local.provider, cfg.local.model, cfg.local.base_url = "llamacpp", "Qwen3.6-35B-A3B", "http://127.0.0.1:8080/v1"
        cfg.claude.worker = cfg.claude.reviewer = cfg.claude.planner = "claude-sonnet-5-5"
        cfg.claude.prices = {"claude-sonnet-5-5": Price(in_per_mtok=3, out_per_mtok=15)}
        cfg.claude.auth = "api_key"
        cfg.stocks.enabled = True
        cfg.proactive.enabled = True
        cfg.watchdog.enabled = False
        repo.mkdir(parents=True)
        (repo / "cli.py").write_text('import argparse\n\n\ndef main():\n    p = argparse.ArgumentParser()\n    p.add_argument("--slow")\n    return p\n')
        (repo / "README.md").write_text("# tandem-cli\n\nA tiny CLI.\n")
        for c in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "-c", "user.name=d", "-c", "user.email=d@d", "commit", "-qm", "init"]):
            subprocess.run(c, cwd=repo, check=True, capture_output=True)
        cfg.autonomy = [AutonomyRule(path=str(repo), level="L1")]
        cfg.connectors.linear_team = "KAO"
        cfg.connectors.github_repos = ["kaorii/tandem-cli"]
    if a.public:
        cfg.public.enabled, cfg.public.hosts, cfg.public.secure_cookies = True, ["127.0.0.1"], False
    config.save(cfg)
    conn = db.connect(home / "tandem.db", embed_dim=4)
    if a.public:
        auth.create_user(conn, "admin", "correct horse battery", admin=True)
        auth.create_user(conn, "alice", "correct horse battery")

    if not a.fresh:
        seed(conn, cfg, repo, approvals, playbooks, spaces, tasks, threads, start_run, end_run, Route, data, desk)

    if not a.no_connectors and not a.fresh:
        canned = {
            "calendar_events": "2026-11-30 08:30 Chemistry lab (bring goggles) @ Room 4\n2026-11-30 15:00 Robotics club",
            "classroom_coursework": "2026-11-30 Math: Worksheet 7 https://classroom.example/1\n2026-12-01 English: Essay draft https://classroom.example/2",
            "gmail_search": "Fri, 28 Nov 2026 | Mr. Lee <lee@school.example> | Lab partners for Monday\n  Please reply with your partner's name.",
            "linear_issues": "KAO-12 [Todo] Finish science fair poster due 2026-12-02 https://linear.app/kao/12",
            "github_ci_runs": "kaorii/tandem-cli run 41 'CI' on main: completed/failure (2026-11-29T07:10) https://github.com/kaorii/tandem-cli/actions/runs/41\n    failed job 7 'test' at step: pytest",
            "github_list_prs": "kaorii/tandem-cli#18 Add --fast flag by kaorii; reviewers requested: you; updated 2026-11-28 https://github.com/kaorii/tandem-cli/pull/18",
        }
        connectors.connected = lambda cfg, acc: acc in ("google", "linear", "github")
        for name, text in canned.items():
            async def f(env, args, _t=text):
                return _t
            setattr(connectors, name, f)
        from tandem.stocks import data as stock_data, desk as stock_desk

        async def offline_bars(conn, http, symbols):  # the demo's seeded bars stay put: same screens every run
            return {}

        async def no_news(http, symbol, n=5):
            return []
        stock_desk.refresh, stock_data.fetch_news = offline_bars, no_news

    def answer(messages, tools):
        last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if "Quick capture" in last:
            return fake.finish("ok")
        if "fundraiser" in last:  # this one fails locally on purpose, so the ladder reaches Claude
            return fake.bad_json()
        return fake.finish("Here's a short answer from the local model.\n\n- It ran on **Qwen3.6 35B-A3B** on this machine.\n"
                           "- Nothing left your computer.\n\n```sh\n# a fenced comment is code, not a heading\ntandem doctor\n```")

    clients = {"local": fake.FakeClient([answer], delay=1.2), "claude": fake.FakeClient([fake.finish("Claude took it from here and finished.")], delay=0.6)}
    daemon = Daemon(cfg, conn, clients=clients, poll_s=0.3) if not a.fresh else None
    if daemon:
        daemon.recover = lambda: None  # keep the seeded approval and held task as they are
    app = create_app(conn, daemon=daemon, port=a.port)

    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, log_level="warning"))
    app.state.quit = lambda: setattr(server, "should_exit", True)

    async def run():
        stop = asyncio.Event()
        d = asyncio.create_task(daemon.run(stop)) if daemon else None
        try:
            await server.serve()
        finally:
            stop.set()
            if d:
                await d
    print(f"demo at http://127.0.0.1:{a.port}/app  (home {home})", flush=True)
    asyncio.run(run())


def seed(conn, cfg, repo, approvals, playbooks, spaces, tasks, threads, start_run, end_run, Route, data, desk):
    import asyncio as aio
    from tandem import auth, criteria, profile, sandbox
    from tandem.memory.store import Memory
    from tandem.db import now
    U = auth.LOCAL

    def chat(th, text, tid, role="user", kind=None):
        conn.execute("INSERT INTO chat (role, text, task_id, owner_id, thread_id, kind, created_at) VALUES (?,?,?,?,?,?,?)",
                     (role, text, tid, None, th, kind, now()))
        threads.touch(conn, th)

    life = spaces.create_space(conn, "Life", "human:ui", kind="life", accounts=["google", "linear"], tint="teal")
    dev = spaces.create_space(conn, "Dev", "human:ui", kind="dev", accounts=["github"], scope_dir=str(repo), tint="violet")
    stocks = spaces.create_space(conn, "Stocks", "human:ui", kind="stocks", tint="amber")
    spaces.create_agent(conn, life, "human:ui", template="life_brief")
    spaces.create_agent(conn, dev, "human:ui", template="dev_watcher")
    spaces.create_agent(conn, stocks, "human:ui", template="stocks_screener")

    # Dev: a finished change with a real sandbox diff and "done when" lines
    th_dev = threads.create(conn, U, "Add a --fast flag to the CLI", dev)
    tid = tasks.create(conn, "Add a --fast flag to the CLI and mention it in the README", title="Add a --fast flag to the CLI",
                       source="chat", scope_dir=str(repo), space_id=dev,
                       criteria=criteria.parse(["`python -c 'import cli'`", "README mentions the new flag"]))
    sb = sandbox.create(tid, str(repo))
    (sb.root / "cli.py").write_text('import argparse\n\n\ndef main():\n    p = argparse.ArgumentParser()\n    p.add_argument("--slow")\n'
                                    '    p.add_argument("--fast", action="store_true", help="skip the slow checks")\n    return p\n')
    (sb.root / "README.md").write_text("# tandem-cli\n\nA tiny CLI.\n\nUse `--fast` to skip the slow checks.\n")
    ctx = type("C", (), {"conn": conn})()
    rid = start_run(ctx, tasks.get(conn, tid), Route("run", 1, "local", "Qwen3.6-35B-A3B", "cheap first: local model"))
    conn.execute("UPDATE runs SET sandbox_ref=?, steps=6 WHERE id=?", (sb.ref(), rid))
    end_run(ctx, rid, "succeeded", diff=sb.diff())
    items = criteria.load(tasks.get(conn, tid))
    items[0].update(status="passed", reason="exited 0")
    items[1].update(status="passed", reason="the README now has a line about --fast")
    criteria.save(conn, tid, items)
    tasks.set_status(conn, tid, "done", "Added a `--fast` flag to `cli.py` and a line about it to the README.\n\n"
                                        "## What changed\n- `cli.py`: new `--fast` option (store_true)\n- `README.md`: one sentence on when to use it")
    chat(th_dev, "Add a --fast flag to the CLI and mention it in the README", tid)
    # ...and an attempt whose command criterion failed: Apply stays off
    tid2 = tasks.create(conn, "Make the tests pass on Python 3.13", title="Make the tests pass on Python 3.13", source="chat",
                        scope_dir=str(repo), space_id=dev, criteria=criteria.parse(["`pytest -q`", "no new warnings"]))
    sb2 = sandbox.create(tid2, str(repo))
    (sb2.root / "cli.py").write_text((sb2.root / "cli.py").read_text() + "\n\ndef fast():\n    return True\n")
    rid2 = start_run(ctx, tasks.get(conn, tid2), Route("run", 2, "local", "Qwen3.6-35B-A3B", "local model, stricter prompt"))
    conn.execute("UPDATE runs SET sandbox_ref=?, steps=9 WHERE id=?", (sb2.ref(), rid2))
    end_run(ctx, rid2, "failed", "tests_failed", "`pytest -q` exited 1: 2 failed", diff=sb2.diff())
    items = criteria.load(tasks.get(conn, tid2))
    items[0].update(status="failed", reason="exited 1: 2 failed, 14 passed")
    criteria.save(conn, tid2, items)
    tasks.set_status(conn, tid2, "failed", "Two tests still fail after two local attempts.")
    chat(th_dev, "Make the tests pass on Python 3.13", tid2)

    # Life: an approval waiting, an agent report, a held-for-Claude task
    th_life = threads.create(conn, U, "Email Mr. Lee about lab partners", life)
    tid3 = tasks.create(conn, "Email Mr. Lee that my lab partner is Mai", title="Email Mr. Lee about lab partners", source="chat", space_id=life)
    rid3 = start_run(ctx, tasks.get(conn, tid3), Route("run", 1, "local", "Qwen3.6-35B-A3B", "cheap first: local model"))
    approvals.request(conn, rid3, tid3, "gmail_send", {"to": "lee@school.example", "subject": "Lab partners",
                                                        "body": "Hi Mr. Lee, my lab partner for Monday is Mai. Thanks!"}, "external",
                      "the user asked me to email the teacher")
    tasks.set_status(conn, tid3, "waiting_approval")
    chat(th_life, "Email Mr. Lee that my lab partner is Mai", tid3)
    aid = conn.execute("SELECT id FROM agents WHERE space_id=?", (life,)).fetchone()[0]
    rep = spaces.run_agent(conn, aid, "trigger:cron", None)
    tasks.set_status(conn, rep, "done", "Morning brief\n2026-11-30 Math: Worksheet 7 (URGENT, due in 24 hours)\n"
                                        "2026-12-01 English: Essay draft\n2026-12-02 Science fair poster (Linear KAO-12)\n\n"
                                        "Reply to Mr. Lee about lab partners today.")
    conn.execute("UPDATE runs SET status='succeeded' WHERE task_id=?", (rep,))
    th_hard = threads.create(conn, U, "Plan the robotics fundraiser budget", life)
    tid4 = tasks.create(conn, "Plan the robotics fundraiser budget in a table with three price points", title="Plan the robotics fundraiser budget",
                        source="chat", space_id=life)
    for rung in (1, 2):
        r = start_run(ctx, tasks.get(conn, tid4), Route("run", rung, "local", "Qwen3.6-35B-A3B", "cheap first: local model"))
        end_run(ctx, r, "failed", "schema_invalid", "the table had no totals column")
    tasks.set_status(conn, tid4, "held_for_claude", "Local attempts failed; waiting for your OK to use Claude")
    chat(th_hard, "Plan the robotics fundraiser budget in a table with three price points", tid4)

    # an idea from the proactive loop
    conn.execute("INSERT INTO proposals (id, title, spec, why, scope_dir, trigger, max_level, created_at) VALUES"
                 " ('p-demo','Add a test for --fast','Write one pytest test that checks --fast parses as True.',"
                 "'The new flag has no test yet.',?, 'idle', 'L1', ?)", (str(repo), now()))

    # Stocks: synthetic bars, a watchlist, a desk run (summary card) and some closed paper trades
    data.store(conn, "SPY", bars(260, 450, 0.0012, 0.02, 0.003))
    data.store(conn, "NVDA", bars(260, 90, 0.0055, 0.045, 0.012))
    data.store(conn, "AMD", bars(260, 120, 0.0035, 0.04, 0.01))
    data.store(conn, "PLTR", bars(260, 20, 0.008, 0.06, 0.02))
    for s in ("NVDA", "AMD", "PLTR"):
        desk.add_symbol(conn, s, "human:ui")
    desk.add_alert(conn, "NVDA", "above", 150, "human:ui")
    for i, (sym, r, pnl) in enumerate((("NVDA", 3.4, 2550.0), ("AMD", -1.0, -750.0), ("PLTR", 1.8, 1350.0), ("AMD", -0.6, -450.0))):
        conn.execute("INSERT INTO paper_trades (id, symbol, side, qty, price, reason, day, r_multiple, pnl, created_at) VALUES"
                     " (?,?,?,?,?,?,?,?,?,?)", (f"t{i}", sym, "sell", 50, 100 + i, "stop" if r < 0 else "trail: close below the 10 EMA",
                                               f"2026-11-{10 + i * 4:02d}", r, pnl, f"2026-11-{10 + i * 4:02d}T21:00:00+00:00"))
    desk.daily_from_bars(conn, cfg)

    aio.run(profile.set_section(conn, Memory(conn), U, "goals", "Get into a good engineering program; finish the robotics season strong", "human:ui"))
    aio.run(profile.set_section(conn, Memory(conn), U, "people", "Mr. Lee (chemistry teacher); Mai (lab partner)", "human:ui"))
    playbooks.seed_examples(conn, U)
    conn.execute("UPDATE playbooks SET enabled=1 WHERE name='standup'")


if __name__ == "__main__":
    main()
