"""Free, delayed market data from Yahoo's public chart and search endpoints, cached in stock_bars.

These endpoints are unofficial: no key, no guarantee, prices delayed. Good enough for daily swing
rules and paper trading; never for real orders.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import httpx

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SEARCH = "https://query1.finance.yahoo.com/v1/finance/search"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Tandem/0.1"}
SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,11}$")


def clean_symbol(s: str) -> str:
    s = (s or "").strip().upper()
    if not SYMBOL.match(s):
        raise ValueError(f"not a ticker symbol: {s!r}")
    return s


def parse_chart(payload: dict) -> tuple[list[dict], dict]:
    """Yahoo chart JSON -> (daily bars oldest first, meta). Days with missing values are skipped."""
    res = (payload.get("chart") or {}).get("result") or []
    if not res:
        err = (payload.get("chart") or {}).get("error") or {}
        raise ValueError(err.get("description") or "no data for that symbol")
    r = res[0]
    meta = r.get("meta") or {}
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    offset = int(meta.get("gmtoffset") or 0)
    bars = []
    for i, ts in enumerate(r.get("timestamp") or []):
        vals = [(q.get(k) or [None] * (i + 1))[i] for k in ("open", "high", "low", "close", "volume")]
        if any(v is None for v in vals[:4]):
            continue
        day = (datetime.fromtimestamp(ts, timezone.utc) + timedelta(seconds=offset)).date().isoformat()
        o, h, lo, c, v = vals
        bars.append({"day": day, "open": float(o), "high": float(h), "low": float(lo), "close": float(c),
                     "volume": float(v or 0)})
    dedup = {b["day"]: b for b in bars}  # the live bar can repeat the last day
    return [dedup[d] for d in sorted(dedup)], meta


async def fetch_chart(http: httpx.AsyncClient, symbol: str, rng: str = "1y", interval: str = "1d") -> tuple[list[dict], dict]:
    r = await http.get(CHART.format(symbol=symbol), params={"range": rng, "interval": interval}, headers=UA)
    if r.status_code == 404:
        raise ValueError(f"{symbol}: unknown symbol")
    r.raise_for_status()
    return parse_chart(r.json())


async def fetch_news(http: httpx.AsyncClient, symbol: str, n: int = 5) -> list[dict]:
    r = await http.get(SEARCH, params={"q": symbol, "newsCount": n, "quotesCount": 0}, headers=UA)
    r.raise_for_status()
    out = []
    for it in r.json().get("news") or []:
        if it.get("title") and it.get("uuid"):
            out.append({"id": it["uuid"], "title": it["title"][:300], "publisher": (it.get("publisher") or "")[:80],
                        "link": it.get("link") or "", "time": it.get("providerPublishTime")})
    return out


def store(conn, symbol: str, bars: list[dict]) -> None:
    conn.executemany("INSERT INTO stock_bars (symbol, day, open, high, low, close, volume) VALUES (?,?,?,?,?,?,?)"
                     " ON CONFLICT(symbol, day) DO UPDATE SET open=excluded.open, high=excluded.high,"
                     " low=excluded.low, close=excluded.close, volume=excluded.volume",
                     [(symbol, b["day"], b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in bars])


def load(conn, symbol: str, n: int = 300, until: str | None = None) -> list[dict]:
    q = "SELECT day, open, high, low, close, volume FROM stock_bars WHERE symbol=?"
    args: list = [symbol]
    if until:
        q += " AND day <= ?"
        args.append(until)
    rows = conn.execute(q + " ORDER BY day DESC LIMIT ?", (*args, n)).fetchall()
    return [dict(r) for r in rows[::-1]]
