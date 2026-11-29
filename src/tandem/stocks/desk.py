"""The stock desk: daily run after the US close, price/news alerts during market hours.

Daily run: refresh bars for the watchlist, the benchmark and anything held; apply exit rules to every
new bar since the last run (so a few days offline catch up correctly); open paper trades only from the
latest day's signals; then DM a summary (a `notify` audit event).
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime

import httpx

from .. import audit, killswitch
from ..db import kv_get, kv_set, new_id, now
from . import data, paper
from . import indicators as ind
from .screener import screen

LAST_DAY = "stocks.last_bar_day"
LAST_RUN = "stocks.last_daily_date"
NEWS_SEEN = "stocks.news_seen"


def ny_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:  # no tz database: approximate with US Eastern standard time
        from datetime import timedelta, timezone
        return datetime.now(timezone(timedelta(hours=-5)))


def market_open(t: datetime) -> bool:
    return t.weekday() < 5 and (9, 30) <= (t.hour, t.minute) < (16, 0)


def last_session_day(t: datetime) -> str:
    """The latest weekday whose close (16:00 New York) has passed. Holidays are not known, so on one a
    refresh is simply tried and finds nothing new."""
    from datetime import timedelta
    d = t.date() if (t.weekday() < 5 and (t.hour, t.minute) >= (16, 0)) else t.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def stale(conn, symbol: str, t: datetime | None = None) -> bool:
    """Fewer than two bars stored, or none from the latest finished session."""
    bars = data.load(conn, symbol, 2)
    return len(bars) < 2 or bars[-1]["day"] < last_session_day(t or ny_now())


def refresh_due(conn, symbol: str, t: datetime | None = None, every_s: float = 3600) -> bool:
    """Fetch now? Always when there is nothing to show; when the bars are only behind, at most once an hour,
    so a market holiday or an offline machine doesn't make every /analyze wait on the network."""
    if len(data.load(conn, symbol, 2)) < 2:
        return True
    if not stale(conn, symbol, t):
        return False
    last = float(kv_get(conn, f"stocks.refresh_tried.{symbol}") or 0)
    if time.time() - last < every_s:
        return False
    kv_set(conn, f"stocks.refresh_tried.{symbol}", str(time.time()))
    return True


def watchlist(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT symbol FROM stock_watchlist ORDER BY symbol")]


def add_symbol(conn, symbol: str, actor: str, note: str = "") -> str:
    s = data.clean_symbol(symbol)
    conn.execute("INSERT INTO stock_watchlist (symbol, note, added_at) VALUES (?,?,?) ON CONFLICT(symbol) DO NOTHING",
                 (s, note[:200], now()))
    audit.log(conn, actor, "watchlist_add", {"symbol": s})
    return s


def remove_symbol(conn, symbol: str, actor: str) -> None:
    s = data.clean_symbol(symbol)
    conn.execute("DELETE FROM stock_watchlist WHERE symbol=?", (s,))
    audit.log(conn, actor, "watchlist_remove", {"symbol": s})


def add_alert(conn, symbol: str, op: str, price: float, actor: str) -> str:
    s = data.clean_symbol(symbol)
    if op not in ("above", "below") or not price > 0:
        raise ValueError("an alert needs above/below and a positive price")
    aid = new_id()
    conn.execute("INSERT INTO stock_alerts (id, symbol, op, price, created_at) VALUES (?,?,?,?,?)",
                 (aid, s, op, float(price), now()))
    audit.log(conn, actor, "stock_alert_added", {"symbol": s, "op": op, "price": price})
    return aid


def _money(x: float) -> str:
    return f"${x:,.2f}"


async def refresh(conn, http, symbols: list[str]) -> dict[str, str]:
    errors = {}
    for s in symbols:
        try:
            bars, _ = await data.fetch_chart(http, s)
            data.store(conn, s, bars)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            errors[s] = str(e)[:200] or type(e).__name__
    return errors


def daily_from_bars(conn, cfg, actor: str = "stocks") -> dict:
    """Everything after the fetch: exits, entries, summary. Separate so it can run on stored bars."""
    s = cfg.stocks
    bench = data.clean_symbol(s.benchmark)
    held = [p["symbol"] for p in paper.positions(conn)]
    symbols = sorted(set(watchlist(conn)) | set(held))
    bench_bars = data.load(conn, bench)
    if not bench_bars:
        return {"ok": False, "why": f"no {bench} prices yet"}
    latest = bench_bars[-1]["day"]
    last_done = kv_get(conn, LAST_DAY)
    if last_done and latest <= last_done:
        return {"ok": True, "new_day": False, "day": latest}
    days = [b["day"] for b in bench_bars if not last_done or b["day"] > last_done][-10:]
    if not last_done:
        days = days[-1:]

    exits = []
    for d in days:  # exits for every day missed, in order
        for sym in [p["symbol"] for p in paper.positions(conn)]:
            bars = data.load(conn, sym, until=d)
            if bars and bars[-1]["day"] == d:
                exits += paper.manage(conn, cfg, sym, bars[-1], ind.ema([b["close"] for b in bars], 10))

    series = {sym: data.load(conn, sym, until=latest) for sym in symbols}
    series[bench] = data.load(conn, bench, until=latest)
    res = screen({k: v for k, v in series.items() if v}, cfg, bench)
    prices = {k: v[-1]["close"] for k, v in series.items() if v}
    factor = res["regime"]["factor"]
    entries = []
    for row in res["rows"]:
        if row.get("day") != latest:
            continue  # stale data for this symbol: never trade on it
        for st in row["setups"]:
            if st.get("trade"):
                if st["kind"] == "short":
                    t = paper.short(conn, cfg, row["symbol"], st["entry"], st["stop"], st["label"], latest, prices)
                else:
                    t = paper.buy(conn, cfg, row["symbol"], st["entry"], st["stop"], st["label"], latest, factor,
                                  prices)
                if t:
                    entries.append(t)
                break
    kv_set(conn, LAST_DAY, latest)
    stats = paper.stats(conn, cfg, prices)
    summary = {"ok": True, "new_day": True, "day": latest, "regime": res["regime"], "entries": entries,
               "exits": exits, "stats": stats, "rows": res["rows"]}
    audit.log(conn, actor, "notify", {"title": f"Stocks after the close ({latest})", "text": summary_text(summary)})
    _post_to_chat(conn, summary)
    summary["agents"] = _run_screener_agents(conn)
    return summary


def _post_to_chat(conn, sm: dict) -> None:
    """The in-app copy of the daily summary: a card in the Stocks space's chat (numbers only, from code)."""
    import json
    from .. import threads
    sp = conn.execute("SELECT id, name FROM spaces WHERE kind='stocks' AND owner_id IS NULL AND archived=0"
                      " ORDER BY created_at LIMIT 1").fetchone()
    if not sp:
        return
    th = threads.for_space(conn, None, sp["id"], f"{sp['name']} reports")
    card = {"day": sm["day"], "regime": sm["regime"], "stats": sm["stats"],
            "entries": [{k: t[k] for k in ("symbol", "side", "qty", "price", "reason")} for t in sm["entries"]],
            "exits": [{k: t[k] for k in ("symbol", "side", "qty", "price", "reason", "r_multiple")} for t in sm["exits"]],
            "watch": [{"symbol": x["symbol"], "label": st["label"]} for x in sm["rows"] for st in x["setups"]
                      if not st.get("trade")][:8]}
    conn.execute("INSERT INTO chat (role, text, owner_id, thread_id, kind, data, created_at) VALUES"
                 " ('note', ?, NULL, ?, 'stocks_summary', ?, ?)",
                 (f"Stocks after the close ({sm['day']})", th, json.dumps(card), now()))
    threads.touch(conn, th)


def _run_screener_agents(conn) -> list[str]:
    """Stocks screener agents run right after the desk has fresh data (US close, any time zone)."""
    from ..spaces import run_agent
    out = []
    for r in conn.execute("SELECT a.id FROM agents a JOIN spaces s ON a.space_id=s.id WHERE a.enabled=1"
                          " AND s.archived=0 AND a.template='stocks_screener'").fetchall():
        out.append(run_agent(conn, r["id"], "trigger:stocks", user=None))
    return out


def summary_text(sm: dict) -> str:
    r, st = sm["regime"], sm["stats"]
    size = {1.0: "full size", 0.5: "half size", 0.0: "no new trades"}.get(r["factor"], f"x{r['factor']}")
    lines = [f"Market: {r['label']} ({size}). Paper equity {_money(st['equity'])} ({st['return_pct']:+.2f}%)."]
    for t in sm["entries"]:
        verb = "Shorted" if t["side"] == "sell" else "Bought"
        lines.append(f"{verb} {t['qty']} {t['symbol']} at {t['price']:.2f}: {t['reason']}")
    for t in sm["exits"]:
        verb = "Covered" if t["side"] == "buy" else "Sold"
        lines.append(f"{verb} {t['qty']} {t['symbol']} at {t['price']:.2f} ({t['r_multiple']:+.1f}R): {t['reason']}")
    watch = [f"{x['symbol']}: {st_['label']}" for x in sm["rows"] for st_ in x["setups"] if not st_.get("trade")]
    if watch:
        lines.append("Watching: " + "; ".join(watch[:8]))
    if not (sm["entries"] or sm["exits"] or watch):
        lines.append("No setups today.")
    lines.append("Paper trading only. Rules are a rough reading of discretionary styles, not advice.")
    return "\n".join(lines)


async def daily(conn, cfg, http, actor: str = "stocks") -> dict:
    s = cfg.stocks
    symbols = sorted(set(watchlist(conn)) | {p["symbol"] for p in paper.positions(conn)} | {data.clean_symbol(s.benchmark)})
    errors = await refresh(conn, http, symbols)
    out = daily_from_bars(conn, cfg, actor)
    out["errors"] = errors
    if errors:
        audit.log(conn, actor, "stocks_fetch_errors", {"errors": errors})
    return out


async def check_alerts(conn, cfg, http, actor: str = "stocks") -> list[str]:
    """Price alerts and fresh headlines. Returns the messages sent."""
    sent = []
    alerts = [dict(r) for r in conn.execute("SELECT * FROM stock_alerts WHERE status='active'")]
    last: dict[str, float] = {}
    for sym in sorted({a["symbol"] for a in alerts}):
        try:
            bars, meta = await data.fetch_chart(http, sym, rng="1d", interval="5m")
            last[sym] = float(meta.get("regularMarketPrice") or bars[-1]["close"])
        except (httpx.HTTPError, ValueError, KeyError, IndexError):
            continue
    for a in alerts:
        p = last.get(a["symbol"])
        if p is None or not (p >= a["price"] if a["op"] == "above" else p <= a["price"]):
            continue
        conn.execute("UPDATE stock_alerts SET status='fired', fired_at=?, fired_price=? WHERE id=? AND status='active'",
                     (now(), p, a["id"]))
        msg = f"{a['symbol']} is {a['op']} {a['price']:.2f} (last {p:.2f}, delayed)."
        audit.log(conn, actor, "notify", {"title": f"Price alert: {a['symbol']}", "text": msg})
        sent.append(msg)
    if cfg.stocks.news:
        seen = json.loads(kv_get(conn, NEWS_SEEN, "null") or "null")
        first = seen is None
        seen = set(seen or [])
        fresh = []
        for sym in watchlist(conn):
            try:
                items = await data.fetch_news(http, sym)
            except (httpx.HTTPError, ValueError, KeyError):
                continue
            for it in items:
                if it["id"] not in seen:
                    seen.add(it["id"])
                    fresh.append(f"{sym}: {it['title']} ({it['publisher']})")
        kv_set(conn, NEWS_SEEN, json.dumps(sorted(seen)[-1000:]))
        if fresh and not first:  # the first look only learns what is already out there
            text = "\n".join(fresh[:10])
            audit.log(conn, actor, "notify", {"title": "Watchlist news", "text": text})
            sent.append(text)
    return sent


class Desk:
    def __init__(self, daemon, http: httpx.AsyncClient | None = None, clock=ny_now):
        self.d, self.clock = daemon, clock
        self.http = http or httpx.AsyncClient(timeout=20, follow_redirects=True)
        self.last_alerts: float | None = None  # monotonic time of the last check; None = never

    async def tick(self) -> str | None:
        cfg, conn = self.d.cfg, self.d.conn
        if not cfg.stocks.enabled or killswitch.engaged():
            return None
        t = self.clock()
        hh, mm = (int(x) for x in cfg.stocks.daily_after.split(":"))
        today = t.date().isoformat()
        if t.weekday() < 5 and (t.hour, t.minute) >= (hh, mm) and kv_get(conn, LAST_RUN) != today:
            kv_set(conn, LAST_RUN, today)
            await daily(conn, cfg, self.http)
            return "daily"
        due = self.last_alerts is None or time.monotonic() - self.last_alerts >= cfg.stocks.alerts_every_min * 60
        if market_open(t) and due:
            self.last_alerts = time.monotonic()
            await check_alerts(conn, cfg, self.http)
            return "alerts"
        return None

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:
                audit.log(self.d.conn, "stocks", "stocks_error", {"error": repr(e)[:300]})
            await asyncio.sleep(60)


def snapshot(conn, cfg) -> dict:
    """What the app shows: the screen on stored bars (no trading), the account, positions and alerts."""
    s = cfg.stocks
    bench = data.clean_symbol(s.benchmark)
    held = paper.positions(conn)
    syms = sorted(set(watchlist(conn)) | {p["symbol"] for p in held})
    series = {k: data.load(conn, k) for k in [*syms, bench]}
    res = screen({k: v for k, v in series.items() if v}, cfg, bench) if series.get(bench) else \
        {"regime": {"factor": 0.0, "label": "unknown", "why": f"no {bench} prices yet: run the desk once"}, "rows": []}
    prices = {k: v[-1]["close"] for k, v in series.items() if v}
    pos = []
    for p in held:
        last = prices.get(p["symbol"], p["entry"])
        sign = 1 if p["side"] == "long" else -1
        r = sign * (p["entry"] - p["initial_stop"])
        pos.append({**p, "last": last, "r_now": round(sign * (last - p["entry"]) / r, 2) if r > 0 else None,
                    "value": round(sign * last * p["qty"], 2)})
    trades = [dict(t) for t in conn.execute("SELECT * FROM paper_trades ORDER BY created_at DESC LIMIT 40")]
    alerts = [dict(a) for a in conn.execute("SELECT * FROM stock_alerts WHERE status != 'deleted'"
                                            " ORDER BY created_at DESC LIMIT 50")]
    return {"enabled": s.enabled, "rules": s.model_dump(), "watchlist": watchlist(conn), "regime": res["regime"],
            "rows": [{k: v for k, v in r.items()} for r in res["rows"]], "stats": paper.stats(conn, cfg, prices),
            "positions": pos, "trades": trades, "alerts": alerts, "last_day": kv_get(conn, LAST_DAY)}
