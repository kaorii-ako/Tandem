"""The "Today" card for an empty chat: a few lines per space, built only from real data.

No model is called. A source that isn't connected is reported as `connected: false` and has no items, so the
app leaves that line out instead of inventing one. Connector text is untrusted: the app shows it as plain
text and never as instructions. Results are cached for 60 seconds per person and space, and the cache is
thrown away as soon as the data behind it changes (a revision read from the database), so a card never shows
a decided approval, an applied diff or a finished agent report.
"""
from __future__ import annotations

import asyncio
import json
import time

from . import approvals, connectors
from .auth import User, visible

CACHE: dict[tuple, tuple[float, tuple, dict]] = {}
TTL = 60.0
EMPTY_PREFIXES = ("no ", "nothing ")

# Writes that can change what Today shows: approvals, tasks (agent reports, held-for-Claude, unapplied diffs),
# the stock desk (watchlist, alerts, positions, trades, new bars), reminders. Comparing this revision catches a write from any path, including the
# daemon's background runs, not only the web API.
WATCH_EVENTS = ("approval_requested", "approval_decided", "approval_expired", "task_created", "task_status",
                "diff_applied", "sandbox_discarded", "notify", "reminder_saved")


def _revision(conn) -> tuple:
    q = ",".join("?" * len(WATCH_EVENTS))
    return (conn.execute(f"SELECT COALESCE(MAX(id),0) FROM audit_log WHERE event IN ({q})",
                         WATCH_EVENTS).fetchone()[0],
            *conn.execute("SELECT COALESCE(MAX(updated_at),''), COUNT(*) FROM tasks").fetchone(),
            *conn.execute("SELECT COUNT(*), COALESCE(MAX(decided_at),'') FROM approvals").fetchone(),
            # the stock desk's lines: watchlist, alerts, open positions and trades
            *conn.execute("SELECT (SELECT COUNT(*) FROM stock_watchlist),"
                          " (SELECT COUNT(*) || ':' || COALESCE(MAX(fired_at),'') || ':' || COALESCE(SUM(status='active'),0)"
                          "  FROM stock_alerts),"
                          " (SELECT COUNT(*) || ':' || COALESCE(SUM(stop),0) || ':' || COALESCE(SUM(qty),0) FROM paper_positions),"
                          " (SELECT COUNT(*) FROM paper_trades), (SELECT COALESCE(MAX(day),'') FROM stock_bars)").fetchone())


def _lines(text: str, n: int, keep=lambda s: True) -> list[str]:
    if not text or text.strip().lower().startswith(EMPTY_PREFIXES):
        return []
    out = []
    for line in text.splitlines():
        if line.strip() and not line.startswith(" ") and keep(line):
            out.append(line.strip()[:220])
    return out[:n]


def _section(items, source: str, connected: bool = True, error: str | None = None) -> dict:
    d = {"items": items, "source": source, "connected": connected}
    if error:
        d["error"] = error
    return d


async def _connector(cfg, conn, account: str, fn: str, args: dict, source: str, n: int, user: User,
                     space: dict | None, keep=lambda s: True, send: str | None = None) -> dict:
    allowed = space is None or account in space["accounts"]  # same rule as agents: a space uses what it lists
    if not (user.admin and allowed and connectors.connected(cfg, account)):
        return _section([], source, connected=False)
    from .tools.registry import Env
    env = Env(cfg, conn, {"id": None, "owner_id": user.id}, "", None)
    try:
        text = await asyncio.wait_for(getattr(connectors, fn)(env, args), 20)
    except Exception as e:  # offline, expired token: say so, never fill in
        return _section([], source, error=f"{type(e).__name__}: {str(e)[:120]}")
    items = [{"text": t, "send": send} if send else {"text": t} for t in _lines(text, min(n, 3), keep)]
    return _section(items, source)


def _latest_report(conn, space_id: str, templates: tuple[str, ...]) -> dict:
    q = ",".join("?" * len(templates))
    r = conn.execute("SELECT t.id, t.title, t.result, t.updated_at FROM tasks t JOIN agents a ON t.agent_id=a.id"
                     f" WHERE t.space_id=? AND a.template IN ({q}) AND t.status='done' AND t.parent_id IS NULL"
                     " ORDER BY t.updated_at DESC LIMIT 1", (space_id, *templates)).fetchone()
    if not r:
        return _section([], "agent report", connected=bool(conn.execute(
            f"SELECT 1 FROM agents WHERE space_id=? AND template IN ({q})", (space_id, *templates)).fetchone()))
    first = next((ln.strip() for ln in (r["result"] or "").splitlines() if ln.strip()), "")
    return _section([{"text": f"{r['title']}: {first[:180]}", "task": r["id"], "at": r["updated_at"]}], "agent report")


def _needs(conn, user: User, space_id: str | None) -> dict:
    apps = [a for a in approvals.pending(conn, user)]
    if space_id:
        ids = {r[0] for r in conn.execute("SELECT id FROM tasks WHERE space_id=?", (space_id,))}
        apps = [a for a in apps if a["task_id"] in ids]
    w, a = visible(user)
    sql = f"SELECT id, title FROM tasks WHERE status='held_for_claude' AND parent_id IS NULL AND {w}"
    args = list(a)
    if space_id:
        sql += " AND space_id=?"
        args.append(space_id)
    held = conn.execute(sql + " ORDER BY updated_at DESC LIMIT 5", args).fetchall()
    items = [{"text": f"Approve {x['tool'].replace('_', ' ')} for “{x['title'][:80]}”", "approval": x["id"],
              "task": x["task_id"]} for x in apps[:5]]
    items += [{"text": f"“{h['title'][:80]}” is waiting for your OK to use Claude", "task": h["id"]} for h in held]
    return _section(items, "Tandem")


def _unapplied(conn, user: User, space_id: str | None) -> dict:
    w, a = visible(user, "t.owner_id")
    sql = ("SELECT t.id, t.title FROM tasks t WHERE t.status='done' AND t.parent_id IS NULL AND "
           f"{w} AND EXISTS (SELECT 1 FROM runs r WHERE r.task_id=t.id AND r.status='succeeded' AND r.diff != ''"
           " AND r.diff IS NOT NULL AND r.sandbox_ref IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM audit_log l WHERE"
           " l.task_id=t.id AND l.event IN ('diff_applied','sandbox_discarded'))")
    args = list(a)
    if space_id:
        sql += " AND t.space_id=?"
        args.append(space_id)
    rows = conn.execute(sql + " ORDER BY t.updated_at DESC LIMIT 5", args).fetchall()
    return _section([{"text": f"Changes ready to review: “{r['title'][:90]}”", "task": r["id"]} for r in rows], "Tandem")


def _stocks(conn, cfg, user: User) -> dict:
    if not user.admin:  # the paper desk is the admin's
        return {"regime": _section([], "stock desk", connected=False)}
    from .stocks.desk import snapshot
    s = snapshot(conn, cfg)
    if not s["watchlist"] and not s["positions"]:
        return {"regime": _section([], "stock desk", connected=False)}
    r, st = s["regime"], s["stats"]
    size = {1.0: "full size", 0.5: "half size", 0.0: "no new trades"}.get(r.get("factor"), "")
    out = {"regime": _section([{"text": f"Market: {r['label']}" + (f" ({size})" if size else ""),
                                "send": "/stocks"}] if r["label"] != "unknown" else [], "stock desk"),
           "account": _section([{"text": f"Paper equity ${st['equity']:,.2f} ({st['return_pct']:+.2f}%)", "send": "/journal"}]
                               + [{"text": f"{p['symbol']} {p['side']} {p['qty']} @ {p['entry']:.2f}"
                                   + (f", {p['r_now']:+.1f}R" if p.get("r_now") is not None else ""),
                                   "send": f"/analyze {p['symbol']}"} for p in s["positions"][:5]], "paper account"),
           "setups": _section([{"text": f"{row['symbol']}: {x['label']}", "send": f"/analyze {row['symbol']}"}
                               for row in s["rows"] for x in row.get("setups", []) if x.get("trade")][:5], "screener")}
    fired = [a for a in s["alerts"] if a["status"] == "fired"][:5]
    out["alerts"] = _section([{"text": f"{a['symbol']} crossed {a['op']} {a['price']:.2f} (at {a['fired_price']:.2f})",
                               "send": f"/analyze {a['symbol']}"} for a in fired], "price alerts")
    return out


async def build(conn, cfg, user: User, space: dict | None) -> dict:
    key = (user.id, space["id"] if space else None)
    rev = _revision(conn)
    hit = CACHE.get(key)
    if hit and hit[1] == rev and time.time() - hit[0] < TTL:
        return hit[2]
    kind = (space or {}).get("kind") or "general"
    sid = space["id"] if space else None
    sections: dict[str, dict] = {"needs": _needs(conn, user, sid)}
    c = lambda *a, **k: _connector(cfg, conn, *a, user=user, space=space, **k)  # noqa: E731
    if kind == "life":
        cal, cw, mail, lin = await asyncio.gather(
            c("google", "calendar_events", {"days": 1}, "Google Calendar", 5, send="What's on my calendar today?"),
            c("google", "classroom_coursework", {"days": 3}, "Google Classroom", 5,
              keep=lambda s: "(turned in)" not in s, send="What coursework is due in the next 3 days?"),
            c("google", "gmail_search", {"query": "in:inbox is:unread -category:promotions -category:social newer_than:3d",
                                         "max": 5}, "Gmail", 5, send="Which emails need a reply from me?"),
            c("linear", "linear_issues", {"mine": True}, "Linear", 5,
              keep=lambda s: " due " in s, send="What Linear issues are due this week?"))
        sections.update(calendar=cal, coursework=cw, email=mail, issues=lin,
                        report=_latest_report(conn, sid, ("life_brief", "school_brief")) if sid else _section([], "agent report", False))
    elif kind == "dev":
        ci, prs = await asyncio.gather(
            c("github", "github_ci_runs", {}, "GitHub Actions", 5, keep=lambda s: "/failure" in s, send="/ci"),
            c("github", "github_list_prs", {}, "GitHub", 5, send="/pr"))
        sections.update(ci=ci, prs=prs, changes=_unapplied(conn, user, sid),
                        report=_latest_report(conn, sid, ("dev_watcher",)) if sid else _section([], "agent report", False))
    elif kind == "stocks":
        sections.update(_stocks(conn, cfg, user))
    out = {"space": sid, "kind": kind, "sections": sections, "built_at": time.time()}
    CACHE[key] = (time.time(), rev, out)
    return out


def clear() -> None:
    CACHE.clear()


def dumps(d: dict) -> str:
    return json.dumps(d, default=str)
