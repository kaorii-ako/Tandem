"""Numbers for the chat's stock cards: one symbol's analysis, the watchlist, and the paper journal.

Everything here is computed from stored daily bars and the paper account, never by a model.
Paper trading and education only; not investment advice.
"""
from __future__ import annotations

from . import data, indicators as ind, paper
from .screener import analyze as screen_one, regime, stop_for

DISCLAIMER = "Paper trading and education only. Not investment advice."
CHART_DAYS = 120


def _aligned(values: list[float], series: list[float], n: int) -> list[float | None]:
    """An indicator series (shorter than values) padded to the last n values, None where it doesn't exist yet."""
    pad = [None] * (len(values) - len(series)) + [round(x, 4) for x in series]
    return pad[-n:]


def _sma_series(values: list[float], n: int) -> list[float]:
    return [sum(values[i - n + 1:i + 1]) / n for i in range(n - 1, len(values))]


def _avwap_series(bars: list[dict], start: int) -> list[float]:
    out, pv, vol = [], 0.0, 0.0
    for b in bars[start:]:
        pv += (b["high"] + b["low"] + b["close"]) / 3 * b["volume"]
        vol += b["volume"]
        out.append(pv / vol if vol > 0 else b["close"])
    return out


def analyze(conn, cfg, symbol: str) -> dict:
    """The analysis card. Needs bars already stored (the API fetches them first if missing)."""
    sym = data.clean_symbol(symbol)
    bars = data.load(conn, sym, 300)
    if len(bars) < 2:
        return {"symbol": sym, "ok": False, "why": f"no prices stored for {sym} yet", "disclaimer": DISCLAIMER}
    s = cfg.stocks
    bench = data.clean_symbol(s.benchmark)
    bench_bars = data.load(conn, bench, 300) if sym != bench else bars
    bench_rs = ind.rs_score([b["close"] for b in bench_bars]) if bench_bars else None
    a = screen_one(sym, bars, cfg, bench_rs)
    closes = [b["close"] for b in bars]
    last, prev = bars[-1], bars[-2]
    n = min(CHART_DAYS, len(bars))
    swing = ind.swing_low_index(bars, 60)
    chart = {
        "days": [b["day"] for b in bars[-n:]],
        "open": [b["open"] for b in bars[-n:]], "high": [b["high"] for b in bars[-n:]],
        "low": [b["low"] for b in bars[-n:]], "close": [b["close"] for b in bars[-n:]],
        "ema10": _aligned(closes, ind.ema_series(closes, 10), n),
        "ema20": _aligned(closes, ind.ema_series(closes, 20), n),
        "sma50": _aligned(closes, _sma_series(closes, 50), n) if len(closes) >= 50 else [None] * n,
        "avwap": _aligned(closes, _avwap_series(bars, swing), n),
        "avwap_from": bars[swing]["day"],
    }
    # RS against the benchmark: how many points the symbol's 3/6-month score beats the market's by
    rs_vs = round(a["rs"] - bench_rs, 1) if a.get("rs") is not None and bench_rs is not None else None
    reg = regime(bench_bars) if len(bench_bars) >= 50 else {"factor": 0.0, "label": "unknown",
                                                           "why": f"not enough {bench} history"}
    trade = next((x for x in a.get("setups", []) if x.get("trade")), None)
    if a.get("ok"):
        stop = trade["stop"] if trade else round(stop_for(last["close"], last["low"], s.stop_pct), 4)
        prices = {sym: last["close"]}
        eq, cash = paper.equity(conn, cfg, prices), paper.account(conn, cfg)["cash"]
        side_short = bool(trade and trade.get("kind") == "short")
        qty = paper.size(cfg, eq, cash, last["close"], stop, reg["factor"] * (0.5 if side_short else 1), side_short)
        plan = {"entry": last["close"], "stop": stop, "risk_per_share": round(abs(last["close"] - stop), 4),
                "qty": qty, "factor": reg["factor"], "risk_pct": s.risk_pct, "from_setup": bool(trade)}
    else:
        plan = None
    why_not = []
    if a.get("ok") and not trade:
        if not a.get("trend"):
            why_not.append("not in an uptrend (needs a close above the 50- and 200-day SMA)")
        if not a.get("beats_market"):
            why_not.append(f"weaker than {bench} over 3 and 6 months")
        if not a.get("moves_enough"):
            why_not.append(f"average daily range under {s.min_adr_pct}%")
        if not why_not:
            why_not.append("no breakout or pullback today")
        if reg["factor"] == 0:
            why_not.append(f"market condition says no new trades ({reg['label']})")
    return {"symbol": sym, "ok": bool(a.get("ok")), "why": a.get("why"), "day": last["day"],
            "last": last["close"], "change": round(last["close"] - prev["close"], 4),
            "change_pct": round(100 * (last["close"] / prev["close"] - 1), 2),
            "checks": {"above_sma50": bool(a.get("sma50") and last["close"] > a["sma50"]),
                       "above_sma200": bool(a.get("sma200") and last["close"] > a["sma200"]),
                       "trend": a.get("trend"), "beats_market": a.get("beats_market"),
                       "moves_enough": a.get("moves_enough")},
            "metrics": {k: (round(a[k], 4) if isinstance(a.get(k), float) else a.get(k))
                        for k in ("sma50", "sma200", "ema10", "ema20", "adr", "r3", "r6", "rs", "avwap", "ext50")},
            "rs_vs_bench": rs_vs, "bench": bench, "setups": a.get("setups", []), "why_not": why_not,
            "plan": plan, "regime": reg, "chart": chart, "disclaimer": DISCLAIMER,
            "rules_note": "Rules are a fixed reading of third-party summaries of Martin Luk's and Ariel Hernandez's "
                          "momentum swing styles; neither made or checked them."}


def watchlist(conn, cfg) -> dict:
    from .desk import watchlist as wl
    out = []
    for sym in wl(conn):
        bars = data.load(conn, sym, 300)
        if len(bars) < 2:
            out.append({"symbol": sym, "ok": False, "why": "no prices yet"})
            continue
        closes = [b["close"] for b in bars]
        e10, e20 = ind.ema(closes, 10), ind.ema(closes, 20)
        a = screen_one(sym, bars, cfg)
        c, p = closes[-1], closes[-2]
        chip = next((x["label"] for x in a.get("setups", []) if x.get("trade")), None) or \
            next((x["kind"].replace("_", " ") for x in a.get("setups", [])), None)
        out.append({"symbol": sym, "ok": True, "last": c, "change_pct": round(100 * (c / p - 1), 2),
                    "vs_ema10": round(100 * (c / e10 - 1), 2) if e10 else None,
                    "vs_ema20": round(100 * (c / e20 - 1), 2) if e20 else None,
                    "setup": chip, "trade": any(x.get("trade") for x in a.get("setups", []))})
    return {"rows": out, "disclaimer": DISCLAIMER}


def journal(conn, cfg, n: int = 20) -> dict:
    """Closed paper trades (each exit with an R multiple) and simple stats."""
    exits = [dict(r) for r in conn.execute("SELECT * FROM paper_trades WHERE r_multiple IS NOT NULL"
                                           " ORDER BY created_at DESC")]
    rs = [t["r_multiple"] for t in exits]
    pnl = [t["pnl"] or 0 for t in exits]
    wins = [r for r in rs if r > 0]
    stats = {"closed": len(exits),
             "win_rate": round(100 * len(wins) / len(rs), 1) if rs else None,
             "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
             # expectancy in R: the average result per trade (win rate x avg win + loss rate x avg loss)
             "expectancy_r": round(sum(rs) / len(rs), 2) if rs else None,
             "avg_win_r": round(sum(wins) / len(wins), 2) if wins else None,
             "avg_loss_r": round(sum(r for r in rs if r <= 0) / max(1, len(rs) - len(wins)), 2) if len(rs) > len(wins) else None,
             "total_pnl": round(sum(pnl), 2),
             "best": max(exits, key=lambda t: t["r_multiple"]) if exits else None,
             "worst": min(exits, key=lambda t: t["r_multiple"]) if exits else None}
    return {"trades": exits[:n], "stats": stats, "disclaimer": DISCLAIMER}
