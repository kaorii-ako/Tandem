"""Paper broker: simulated cash, positions and fills on daily bars. No brokerage, no real money.

Entries fill at the signal day's close. Exits are checked on each later daily bar, in this order:
  1. stop:     the low reached the stop -> sell everything at the stop (or the open, if it gapped below)
  2. partial:  the high reached entry + 3R -> sell a third there
  3. trail:    after the partial, a close below the 10 EMA -> sell the rest at the close
R = entry - initial stop. Risk per trade = equity x risk_pct x market factor.
Shorts (optional) mirror this: stop above, a third covered at entry - 3R, the rest on a close above the 10 EMA.
A short adds its proceeds to cash and owes the shares back, so equity = cash + longs - shorts at market.
"""
from __future__ import annotations

import math

from .. import audit
from ..db import new_id, now, tx


def account(conn, cfg) -> dict:
    r = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
    if not r:
        cash = cfg.stocks.starting_cash
        conn.execute("INSERT INTO paper_account (id, cash, start_equity, created_at) VALUES (1,?,?,?)", (cash, cash, now()))
        r = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
    return dict(r)


def positions(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM paper_positions ORDER BY opened_at")]


def equity(conn, cfg, prices: dict[str, float]) -> float:
    a = account(conn, cfg)
    sign = {"long": 1, "short": -1}
    return a["cash"] + sum(sign[p["side"]] * p["qty"] * prices.get(p["symbol"], p["entry"]) for p in positions(conn))


def _trade(conn, symbol, side, qty, price, reason, day, r_multiple=None, pnl=None) -> dict:
    t = {"id": new_id(), "symbol": symbol, "side": side, "qty": qty, "price": round(price, 4), "reason": reason,
         "day": day, "r_multiple": None if r_multiple is None else round(r_multiple, 2),
         "pnl": None if pnl is None else round(pnl, 2)}
    conn.execute("INSERT INTO paper_trades (id, symbol, side, qty, price, reason, day, r_multiple, pnl, created_at)"
                 " VALUES (?,?,?,?,?,?,?,?,?,?)", (*t.values(), now()))
    audit.log(conn, "stocks", "paper_trade", t)
    return t


def size(cfg, equity_now: float, cash: float, entry: float, stop: float, factor: float, short: bool = False) -> int:
    s = cfg.stocks
    per_share = (stop - entry) if short else (entry - stop)
    if per_share <= 0 or factor <= 0:
        return 0
    by_risk = equity_now * s.risk_pct / 100 * factor / per_share
    by_cap = equity_now * s.max_position_pct / 100 / entry
    return max(0, math.floor(min(by_risk, by_cap, cash / entry)))


def buy(conn, cfg, symbol: str, entry: float, stop: float, setup: str, day: str, factor: float,
        prices: dict[str, float]) -> dict | None:
    """Open a position if the rules allow it. Returns the trade, or None with nothing changed."""
    with tx(conn):
        if conn.execute("SELECT 1 FROM paper_positions WHERE symbol=?", (symbol,)).fetchone():
            return None
        if len(positions(conn)) >= cfg.stocks.max_positions:
            return None
        a = account(conn, cfg)
        qty = size(cfg, equity(conn, cfg, prices), a["cash"], entry, stop, factor)
        if qty < 1:
            return None
        conn.execute("UPDATE paper_account SET cash = cash - ? WHERE id=1", (qty * entry,))
        conn.execute("INSERT INTO paper_positions (symbol, qty, entry, stop, initial_stop, setup, opened_at, opened_day)"
                     " VALUES (?,?,?,?,?,?,?,?)", (symbol, qty, entry, stop, stop, setup, now(), day))
        risk = 100 * (entry - stop) / entry
        return _trade(conn, symbol, "buy", qty, entry, f"{setup}; stop {stop:.2f} ({risk:.1f}% risk)", day)


def short(conn, cfg, symbol: str, entry: float, stop: float, setup: str, day: str,
          prices: dict[str, float]) -> dict | None:
    """Open a paper short at half size (counter-trend). Margin is not modelled beyond the position cap."""
    with tx(conn):
        if conn.execute("SELECT 1 FROM paper_positions WHERE symbol=?", (symbol,)).fetchone():
            return None
        if len(positions(conn)) >= cfg.stocks.max_positions or stop <= entry:
            return None
        eq = equity(conn, cfg, prices)
        qty = size(cfg, eq, eq, entry, stop, 0.5, short=True)
        if qty < 1:
            return None
        conn.execute("UPDATE paper_account SET cash = cash + ? WHERE id=1", (qty * entry,))
        conn.execute("INSERT INTO paper_positions (symbol, qty, entry, stop, initial_stop, setup, opened_at, opened_day,"
                     " side) VALUES (?,?,?,?,?,?,?,?, 'short')", (symbol, qty, entry, stop, stop, setup, now(), day))
        risk = 100 * (stop - entry) / entry
        return _trade(conn, symbol, "sell", qty, entry, f"short: {setup}; stop {stop:.2f} ({risk:.1f}% risk)", day)


def _cover(conn, p, qty, price, reason, day) -> dict:
    r = (p["entry"] - price) / (p["initial_stop"] - p["entry"])
    conn.execute("UPDATE paper_account SET cash = cash - ? WHERE id=1", (qty * price,))
    if qty >= p["qty"]:
        conn.execute("DELETE FROM paper_positions WHERE symbol=?", (p["symbol"],))
    else:
        conn.execute("UPDATE paper_positions SET qty = qty - ?, partial_taken = 1 WHERE symbol=?", (qty, p["symbol"]))
    return _trade(conn, p["symbol"], "buy", qty, price, f"cover: {reason}", day, r, (p["entry"] - price) * qty)


def _manage_short(conn, cfg, p: dict, bar: dict, ema10: float | None) -> list[dict]:
    out = []
    if bar["high"] >= p["stop"]:
        fill = max(bar["open"], p["stop"])
        return [_cover(conn, p, p["qty"], fill, "stop" + (" (gapped above)" if fill > p["stop"] else ""), bar["day"])]
    target = p["entry"] - cfg.stocks.partial_r * (p["initial_stop"] - p["entry"])
    if not p["partial_taken"] and bar["low"] <= target:
        third = p["qty"] // 3
        if third >= 1:
            out.append(_cover(conn, p, third, target, f"covered a third at {cfg.stocks.partial_r:g}R", bar["day"]))
            p["qty"] -= third
        else:
            conn.execute("UPDATE paper_positions SET partial_taken = 1 WHERE symbol=?", (p["symbol"],))
        p["partial_taken"] = 1
    if p["partial_taken"] and ema10 is not None and bar["close"] > ema10:
        out.append(_cover(conn, p, p["qty"], bar["close"], f"closed above the 10 EMA ({ema10:.2f})", bar["day"]))
    return out


def _sell(conn, p, qty, price, reason, day) -> dict:
    r = (price - p["entry"]) / (p["entry"] - p["initial_stop"])
    conn.execute("UPDATE paper_account SET cash = cash + ? WHERE id=1", (qty * price,))
    if qty >= p["qty"]:
        conn.execute("DELETE FROM paper_positions WHERE symbol=?", (p["symbol"],))
    else:
        conn.execute("UPDATE paper_positions SET qty = qty - ?, partial_taken = 1 WHERE symbol=?", (qty, p["symbol"]))
    return _trade(conn, p["symbol"], "sell", qty, price, reason, day, r, (price - p["entry"]) * qty)


def manage(conn, cfg, symbol: str, bar: dict, ema10: float | None) -> list[dict]:
    """Apply the exit rules to one position with one new daily bar."""
    out = []
    with tx(conn):
        r = conn.execute("SELECT * FROM paper_positions WHERE symbol=?", (symbol,)).fetchone()
        if not r or bar["day"] <= r["opened_day"]:
            return out
        p = dict(r)
        if p["side"] == "short":
            return _manage_short(conn, cfg, p, bar, ema10)
        if bar["low"] <= p["stop"]:
            fill = min(bar["open"], p["stop"])
            return [_sell(conn, p, p["qty"], fill, "stop" + (" (gapped below)" if fill < p["stop"] else ""), bar["day"])]
        target = p["entry"] + cfg.stocks.partial_r * (p["entry"] - p["initial_stop"])
        if not p["partial_taken"] and bar["high"] >= target:
            third = p["qty"] // 3
            if third >= 1:
                out.append(_sell(conn, p, third, target, f"took a third at {cfg.stocks.partial_r:g}R", bar["day"]))
                p["qty"] -= third
            else:  # too few shares to split: keep them all and start trailing
                conn.execute("UPDATE paper_positions SET partial_taken = 1 WHERE symbol=?", (symbol,))
            p["partial_taken"] = 1
        if p["partial_taken"] and ema10 is not None and bar["close"] < ema10:
            out.append(_sell(conn, p, p["qty"], bar["close"], f"closed below the 10 EMA ({ema10:.2f})", bar["day"]))
    return out


def stats(conn, cfg, prices: dict[str, float]) -> dict:
    a = account(conn, cfg)
    eq = equity(conn, cfg, prices)
    sells = [dict(r) for r in conn.execute("SELECT r_multiple, pnl FROM paper_trades WHERE side='sell'")]
    wins = [s for s in sells if (s["pnl"] or 0) > 0]
    return {"cash": round(a["cash"], 2), "equity": round(eq, 2), "start": a["start_equity"],
            "return_pct": round(100 * (eq / a["start_equity"] - 1), 2), "closed": len(sells),
            "win_rate": round(100 * len(wins) / len(sells), 1) if sells else None,
            "avg_r": round(sum(s["r_multiple"] or 0 for s in sells) / len(sells), 2) if sells else None}


def reset(conn, cfg, actor: str) -> None:
    with tx(conn):
        conn.execute("DELETE FROM paper_positions")
        conn.execute("DELETE FROM paper_trades")
        conn.execute("DELETE FROM paper_account")
        account(conn, cfg)
        audit.log(conn, actor, "paper_reset", {"cash": cfg.stocks.starting_cash})
