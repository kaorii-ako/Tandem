"""Screener + setups: a fixed-rule reading of two discretionary momentum swing styles.

The rules are drawn from third-party summaries of Martin Luk's and Ariel Hernandez's public material,
not from anything they verified. Both trade by judgment; these rules only flag candidates.

Trend:     close above the 50- and 200-day SMA.
Strength:  relative-strength score = mean of 3- and 6-month returns; ranked 1-99 within the watchlist
           and compared with the benchmark (a trade needs to be beating the market).
Setups:    breakout   tight 10-day range, today's close through the prior 20-day high (trade);
                      within 3% of it (watch)
           pullback   today's low reached the 10 or 20 EMA, or the AVWAP from the recent swing low,
                      and the close held above it (trade)
           extended   very far above the 50-day SMA: a short-side watch; with allow_shorts, a close back
                      under the 10 EMA is a paper short (stop at the day's high or stop_pct, half size)
Market:    the benchmark above its 21 EMA and 50 SMA = full size; above one = half; below both = no new trades.
"""
from __future__ import annotations

from . import indicators as ind


def regime(bars: list[dict]) -> dict:
    closes = [b["close"] for b in bars]
    e21, s50 = ind.ema(closes, 21), ind.sma(closes, 50)
    if e21 is None or s50 is None:
        return {"factor": 0.0, "label": "unknown", "why": "not enough benchmark history"}
    c = closes[-1]
    above = (c > e21) + (c > s50)
    label = {2: "risk on", 1: "mixed", 0: "risk off"}[above]
    factor = {2: 1.0, 1: 0.5, 0: 0.0}[above]
    why = (f"close {c:.2f} is {'above' if c > e21 else 'below'} the 21 EMA ({e21:.2f}) and "
           f"{'above' if c > s50 else 'below'} the 50 SMA ({s50:.2f})")
    return {"factor": factor, "label": label, "why": why, "day": bars[-1]["day"]}


def stop_for(entry: float, day_low: float, stop_pct: float) -> float:
    """The day's low when it is the tighter stop (and really below the entry), else stop_pct below entry."""
    widest = entry * (1 - stop_pct / 100)
    return day_low if widest <= day_low < entry * 0.995 else widest


def short_stop_for(entry: float, day_high: float, stop_pct: float) -> float:
    """The day's high when it is the tighter stop (and really above the entry), else stop_pct above entry."""
    widest = entry * (1 + stop_pct / 100)
    return day_high if entry * 1.005 < day_high <= widest else widest


def analyze(symbol: str, bars: list[dict], cfg, bench_rs: float | None = None) -> dict:
    """Metrics and setups for the latest bar. Needs about 200 bars for the full trend check."""
    s = cfg.stocks
    out = {"symbol": symbol, "setups": [], "ok": False}
    if len(bars) < 30:
        out["why"] = f"only {len(bars)} days of history"
        return out
    closes = [b["close"] for b in bars]
    today, prior = bars[-1], bars[:-1]
    c = today["close"]
    m = {"day": today["day"], "close": c, "sma50": ind.sma(closes, 50), "sma200": ind.sma(closes, 200),
         "ema10": ind.ema(closes, 10), "ema20": ind.ema(closes, 20), "adr": ind.adr_pct(bars, 20),
         "r3": ind.ret(closes, 63), "r6": ind.ret(closes, 126), "rs": ind.rs_score(closes),
         "avwap": ind.avwap(bars, ind.swing_low_index(bars, 60))}
    m["ext50"] = 100 * (c / m["sma50"] - 1) if m["sma50"] else None
    out.update(m, ok=True)
    trend = bool(m["sma50"] and m["sma200"] and c > m["sma50"] and c > m["sma200"])
    beats = bench_rs is None or (m["rs"] is not None and m["rs"] > bench_rs)
    moves = m["adr"] is not None and m["adr"] >= s.min_adr_pct
    out.update(trend=trend, beats_market=beats, moves_enough=moves)
    tradeable = trend and beats and moves

    def add(kind, label, trade, trigger=None):
        st = {"kind": kind, "label": label, "trade": bool(trade and tradeable)}
        if st["trade"]:
            st.update(entry=c, stop=round(stop_for(c, today["low"], s.stop_pct), 4))
        if trigger:
            st["trigger"] = round(trigger, 2)
        out["setups"].append(st)

    if len(prior) >= 20 and m["adr"]:
        high20 = max(b["high"] for b in prior[-20:])
        last10 = prior[-10:]
        tight = 100 * (max(b["high"] for b in last10) - min(b["low"] for b in last10)) / c <= 2.5 * m["adr"]
        if trend and tight and c > high20:
            add("breakout", f"broke out of a tight range through {high20:.2f}", True)
        elif trend and tight and c >= 0.97 * high20:
            add("breakout_watch", f"tight range, {100 * (high20 / c - 1):.1f}% under the 20-day high", False, high20)

    for name in ("ema10", "ema20", "avwap"):
        level = m[name]
        if trend and level and today["low"] <= level * 1.005 and c >= level:
            label = {"ema10": "10 EMA", "ema20": "20 EMA", "avwap": "AVWAP from the swing low"}[name]
            add("pullback", f"pulled back to the {label} ({level:.2f}) and held", True)
            break

    if m["ext50"] is not None and m["ext50"] >= s.extended_pct:
        lost = m["ema10"] is not None and c < m["ema10"]
        if s.allow_shorts and lost and moves:
            out["setups"].append({"kind": "short", "trade": True, "entry": c,
                                  "stop": round(short_stop_for(c, today["high"], s.stop_pct), 4),
                                  "label": f"{m['ext50']:.0f}% above the 50-day SMA and closed under the 10 EMA: short"})
        else:
            add("extended", f"{m['ext50']:.0f}% above the 50-day SMA: very extended (short watch"
                + ("" if s.allow_shorts else ", not traded") + ")", False)
    return out


def screen(series: dict[str, list[dict]], cfg, bench: str) -> dict:
    """{symbol: bars} -> regime, ranked rows (benchmark excluded from rows)."""
    bench_bars = series.get(bench) or []
    reg = regime(bench_bars) if bench_bars else {"factor": 0.0, "label": "unknown", "why": f"no {bench} data"}
    bench_rs = ind.rs_score([b["close"] for b in bench_bars]) if bench_bars else None
    rows = {s: analyze(s, bars, cfg, bench_rs) for s, bars in series.items() if s != bench}
    ranks = ind.percentile_ranks({s: r["rs"] for s, r in rows.items() if r.get("rs") is not None})
    for s, r in rows.items():
        r["rs_rank"] = ranks.get(s)
    ordered = sorted(rows.values(), key=lambda r: (-(r.get("rs_rank") or 0), r["symbol"]))
    return {"regime": reg, "bench": bench, "bench_rs": bench_rs, "rows": ordered}
