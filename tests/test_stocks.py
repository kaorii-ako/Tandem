import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from evals.harness import make_cfg
from tandem import db, killswitch
from tandem.stocks import data, desk, paper
from tandem.stocks import indicators as ind
from tandem.stocks.screener import analyze, regime, screen, stop_for


def days(n, start=date(2025, 1, 2)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def trend(n=260, start=100.0, step=0.004, rng=0.04, vol=1e6):
    """Steady trend: each close `step` above the last, daily range about `rng`."""
    bars, c = [], start
    for d in days(n):
        o = c
        c = c * (1 + step)
        bars.append({"day": d, "open": o, "high": max(o, c) * (1 + rng / 2), "low": min(o, c) * (1 - rng / 2),
                     "close": c, "volume": vol})
    return bars


def with_pullback(bars):
    """Make the last bar dip to the 10 EMA and close above it."""
    b = [dict(x) for x in bars]
    prev = b[-2]["close"]
    b[-1].update(open=prev, close=prev * 0.996)
    e10 = ind.ema([x["close"] for x in b], 10)
    assert b[-1]["close"] > e10
    b[-1].update(low=e10 * 0.999, high=prev * 1.002)
    return b


@pytest.fixture
def cfg(tmp_path):
    c = make_cfg(tmp_path, {})
    c.stocks.enabled = True
    return c


@pytest.fixture
def sconn(tmp_path):
    return db.connect(tmp_path / "s.db", embed_dim=4)


# ---------- indicators ----------

def test_indicators():
    assert ind.sma([1, 2, 3, 4], 2) == 3.5 and ind.sma([1], 2) is None
    assert ind.ema([2, 4, 6], 3) == 4  # seeded with the SMA
    e = ind.ema([2, 4, 6, 8], 3)
    assert e == pytest.approx(8 * 0.5 + 4 * 0.5)
    assert ind.ret([100, 110], 1) == pytest.approx(10)
    bars = [{"high": 11, "low": 10, "close": 10.5, "volume": 1}, {"high": 22, "low": 20, "close": 21, "volume": 3}]
    assert ind.adr_pct(bars, 2) == pytest.approx(10)
    assert ind.avwap(bars, 0) == pytest.approx(((31.5 / 3) * 1 + 21 * 3) / 4)
    assert ind.swing_low_index(bars, 60) == 0
    r = ind.percentile_ranks({"A": 1, "B": 5, "C": 3})
    assert r == {"A": 1, "C": 50, "B": 99} and ind.percentile_ranks({"A": 1}) == {"A": 50}


def chart_json(bars, meta=None):
    ts = [int(datetime.fromisoformat(b["day"]).replace(hour=14, minute=30, tzinfo=timezone.utc).timestamp()) for b in bars]
    q = {k: [b[k] for b in bars] for k in ("open", "high", "low", "close", "volume")}
    return {"chart": {"result": [{"meta": {"gmtoffset": -18000, **(meta or {})}, "timestamp": ts,
                                  "indicators": {"quote": [q]}}], "error": None}}


def test_parse_chart_skips_gaps_and_dedupes():
    bars = trend(3)
    j = chart_json(bars + [dict(bars[-1], close=999)])
    j["chart"]["result"][0]["indicators"]["quote"][0]["close"][1] = None
    out, meta = data.parse_chart(j)
    assert [b["day"] for b in out] == [bars[0]["day"], bars[2]["day"]] and out[-1]["close"] == 999
    with pytest.raises(ValueError):
        data.parse_chart({"chart": {"result": None, "error": {"description": "No data found"}}})


def test_symbols():
    assert data.clean_symbol(" nvda ") == "NVDA" and data.clean_symbol("BRK.B") == "BRK.B"
    for bad in ("", "DROP TABLE", "../x", "A" * 20):
        with pytest.raises(ValueError):
            data.clean_symbol(bad)


# ---------- screener ----------

def test_stop_uses_day_low_only_when_tighter():
    assert stop_for(100, 98.5, 3) == 98.5
    assert stop_for(100, 95, 3) == pytest.approx(97)
    assert stop_for(100, 99.9, 3) == pytest.approx(97)  # low at the entry: no real stop there


def test_regime():
    assert regime(trend(80))["label"] == "risk on" and regime(trend(80))["factor"] == 1.0
    down = regime(trend(80, step=-0.004))
    assert down["label"] == "risk off" and down["factor"] == 0.0
    assert regime(trend(10))["label"] == "unknown"


def test_pullback_in_a_strong_stock_is_a_trade(cfg):
    bars = with_pullback(trend())
    bench = trend(step=0.001, rng=0.01)
    r = analyze("NVDA", bars, cfg, ind.rs_score([b["close"] for b in bench]))
    assert r["trend"] and r["beats_market"] and r["moves_enough"]
    pb = [s for s in r["setups"] if s["kind"] == "pullback"]
    assert pb and pb[0]["trade"] and "10 EMA" in pb[0]["label"]
    assert pb[0]["stop"] < pb[0]["entry"] and pb[0]["stop"] >= pb[0]["entry"] * 0.97


def test_weak_stock_is_never_traded(cfg):
    bars = with_pullback(trend(step=0.001))
    strong_bench = ind.rs_score([b["close"] for b in trend(step=0.004)])
    r = analyze("SLOW", bars, cfg, strong_bench)
    assert not r["beats_market"] and not any(s["trade"] for s in r["setups"])
    calm = analyze("CALM", with_pullback(trend(rng=0.01)), cfg, None)
    assert not calm["moves_enough"] and not any(s["trade"] for s in calm["setups"])


def test_tight_range_breakout(cfg):
    bars = trend(250)
    top = bars[-1]["close"]
    for d in days(12, start=date.fromisoformat(bars[-1]["day"]) + timedelta(days=1)):
        bars.append({"day": d, "open": top, "high": top * 1.012, "low": top * 0.99, "close": top, "volume": 1e6})
    watch = analyze("X", bars, cfg, None)
    assert any(s["kind"] == "breakout_watch" and not s["trade"] for s in watch["setups"])
    nxt = (date.fromisoformat(bars[-1]["day"]) + timedelta(days=3)).isoformat()
    bars.append({"day": nxt, "open": top, "high": top * 1.04, "low": top * 0.995, "close": top * 1.035, "volume": 3e6})
    hit = analyze("X", bars, cfg, None)
    bo = [s for s in hit["setups"] if s["kind"] == "breakout"]
    assert bo and bo[0]["trade"]


def test_very_extended_is_a_watch_only(cfg):
    r = analyze("HOT", trend(step=0.012), cfg, None)
    ext = [s for s in r["setups"] if s["kind"] == "extended"]
    assert ext and not ext[0]["trade"] and r["ext50"] >= 30


def test_screen_ranks(cfg):
    res = screen({"SPY": trend(step=0.001), "A": trend(step=0.004), "B": trend(step=0.002)}, cfg, "SPY")
    assert [r["symbol"] for r in res["rows"]] == ["A", "B"] and res["rows"][0]["rs_rank"] == 99


# ---------- paper broker ----------

def test_sizing(cfg):
    # $100k, 0.75% risk = $750; $3/share risk -> 250 shares, but 25% cap = $25k / 100 = 250
    assert paper.size(cfg, 100_000, 100_000, 100, 97, 1.0) == 250
    assert paper.size(cfg, 100_000, 100_000, 100, 99, 1.0) == 250  # risk says 750, cap says 250
    assert paper.size(cfg, 100_000, 100_000, 100, 97, 0.5) == 125
    assert paper.size(cfg, 100_000, 100_000, 100, 97, 0.0) == 0
    assert paper.size(cfg, 100_000, 1_000, 100, 97, 1.0) == 10  # cash-limited
    assert paper.size(cfg, 100_000, 100_000, 100, 101, 1.0) == 0


def bar(day, o, h, l, c):
    return {"day": day, "open": o, "high": h, "low": l, "close": c, "volume": 1}


def test_stop_partial_and_trail(cfg, sconn):
    t = paper.buy(sconn, cfg, "AAA", 100, 97, "pullback", "2026-01-05", 1.0, {})
    assert t["qty"] == 250 and paper.account(sconn, cfg)["cash"] == 75_000
    assert paper.buy(sconn, cfg, "AAA", 100, 97, "again", "2026-01-05", 1.0, {}) is None  # one position per symbol
    assert paper.manage(sconn, cfg, "AAA", bar("2026-01-05", 100, 120, 50, 100), 90) == []  # same day: untouched
    out = paper.manage(sconn, cfg, "AAA", bar("2026-01-06", 101, 109.5, 100.5, 108), 104)
    assert [(x["qty"], x["price"], x["r_multiple"]) for x in out] == [(83, 109.0, 3.0)]  # a third at 3R
    out = paper.manage(sconn, cfg, "AAA", bar("2026-01-07", 108, 110, 105, 106), 104)
    assert out == []  # still above the 10 EMA
    out = paper.manage(sconn, cfg, "AAA", bar("2026-01-08", 106, 106, 102, 103), 104)
    assert [(x["qty"], x["price"]) for x in out] == [(167, 103.0)]
    assert paper.positions(sconn) == []
    st = paper.stats(sconn, cfg, {})
    assert st["closed"] == 2 and st["win_rate"] == 100.0
    assert st["equity"] == pytest.approx(100_000 + 83 * 9 + 167 * 3)


def test_stop_and_gap(cfg, sconn):
    paper.buy(sconn, cfg, "BBB", 50, 48.5, "breakout", "2026-01-05", 1.0, {})
    out = paper.manage(sconn, cfg, "BBB", bar("2026-01-06", 49, 49.5, 48.0, 48.2), 49)
    assert out[0]["price"] == 48.5 and out[0]["reason"] == "stop" and out[0]["r_multiple"] == -1.0
    paper.buy(sconn, cfg, "CCC", 50, 48.5, "breakout", "2026-01-05", 1.0, {})
    out = paper.manage(sconn, cfg, "CCC", bar("2026-01-06", 45, 46, 44, 45.5), 49)
    assert out[0]["price"] == 45 and "gapped" in out[0]["reason"]


def test_max_positions(cfg, sconn):
    cfg.stocks.max_positions = 2
    for s in ("A", "B"):
        assert paper.buy(sconn, cfg, s, 10, 9.7, "x", "2026-01-05", 1.0, {})
    assert paper.buy(sconn, cfg, "C", 10, 9.7, "x", "2026-01-05", 1.0, {}) is None
    paper.reset(sconn, cfg, "human:test")
    assert paper.positions(sconn) == [] and paper.account(sconn, cfg)["cash"] == 100_000


# ---------- the desk ----------

def test_daily_trades_once_per_new_bar_and_catches_up(cfg, sconn):
    desk.add_symbol(sconn, "nvda", "human:test")
    stock, spy = with_pullback(trend()), trend(step=0.001, rng=0.01)
    data.store(sconn, "NVDA", stock)
    data.store(sconn, "SPY", spy)
    sm = desk.daily_from_bars(sconn, cfg)
    assert sm["new_day"] and [t["symbol"] for t in sm["entries"]] == ["NVDA"]
    assert "Bought" in desk.summary_text(sm) and "Market: risk on" in desk.summary_text(sm)
    note = sconn.execute("SELECT data FROM audit_log WHERE event='notify'").fetchone()
    assert "NVDA" in json.loads(note[0])["text"]
    assert desk.daily_from_bars(sconn, cfg)["new_day"] is False  # same bar: nothing happens twice

    pos = paper.positions(sconn)[0]
    nxt = days(3, start=date.fromisoformat(stock[-1]["day"]) + timedelta(days=1))
    data.store(sconn, "SPY", [dict(spy[-1], day=d) for d in nxt])
    data.store(sconn, "NVDA", [bar(nxt[0], pos["entry"], pos["entry"] * 1.01, pos["entry"] * 0.995, pos["entry"]),
                               bar(nxt[1], pos["entry"], pos["entry"], pos["stop"] * 0.99, pos["stop"])])
    sm = desk.daily_from_bars(sconn, cfg)  # two missed days: the stop on day 2 is found
    assert [t["reason"] for t in sm["exits"]] == ["stop"] and sm["day"] == nxt[2]
    assert sm["entries"] == []  # NVDA has no bar on the latest day: stale data is never traded


def test_daily_fetches_over_http(cfg, sconn):
    desk.add_symbol(sconn, "NVDA", "human:test")
    payloads = {"NVDA": chart_json(with_pullback(trend())), "SPY": chart_json(trend(step=0.001, rng=0.01))}

    def handler(req):
        sym = req.url.path.rsplit("/", 1)[-1]
        if sym in payloads:
            return httpx.Response(200, json=payloads[sym])
        return httpx.Response(404)
    desk.add_symbol(sconn, "ZZZZ", "human:test")
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    sm = asyncio.run(desk.daily(sconn, cfg, http))
    assert sm["new_day"] and "ZZZZ" in sm["errors"] and sm["entries"][0]["symbol"] == "NVDA"


def test_price_alerts_and_news(cfg, sconn):
    desk.add_symbol(sconn, "NVDA", "human:test")
    desk.add_alert(sconn, "NVDA", "above", 150, "human:test")
    with pytest.raises(ValueError):
        desk.add_alert(sconn, "NVDA", "sideways", 1, "human:test")
    state = {"price": 140, "news": [{"uuid": "n1", "title": "Old story", "publisher": "Wire"}]}

    def handler(req):
        if "search" in req.url.path:
            return httpx.Response(200, json={"news": state["news"]})
        return httpx.Response(200, json=chart_json(trend(3), {"regularMarketPrice": state["price"]}))
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(desk.check_alerts(sconn, cfg, http)) == []  # first look learns existing news
    state["price"] = 151
    state["news"] = state["news"] + [{"uuid": "n2", "title": "Fresh story", "publisher": "Wire"}]
    sent = asyncio.run(desk.check_alerts(sconn, cfg, http))
    assert any("above 150.00" in m for m in sent) and any("Fresh story" in m and "Old" not in m for m in sent)
    assert asyncio.run(desk.check_alerts(sconn, cfg, http)) == []  # fired once; news seen


def test_desk_clock(cfg, sconn):
    ny = timezone(timedelta(hours=-5))
    clock = {"t": datetime(2026, 11, 27, 12, 0, tzinfo=ny)}  # Friday noon
    calls = []

    async def fake_daily(conn, c, http, actor="stocks"):
        calls.append("daily")
        return {}

    async def fake_alerts(conn, c, http, actor="stocks"):
        calls.append("alerts")
        return []
    orig = desk.daily, desk.check_alerts
    desk.daily, desk.check_alerts = fake_daily, fake_alerts
    try:
        d = desk.Desk(SimpleNamespace(cfg=cfg, conn=sconn), http=object(), clock=lambda: clock["t"])
        assert asyncio.run(d.tick()) == "alerts"
        assert asyncio.run(d.tick()) is None  # alerts are throttled
        clock["t"] = clock["t"].replace(hour=16, minute=25)
        assert asyncio.run(d.tick()) == "daily"
        assert asyncio.run(d.tick()) is None  # once a day
        clock["t"] = datetime(2026, 11, 28, 17, 0, tzinfo=ny)  # Saturday
        assert asyncio.run(d.tick()) is None
        killswitch.engage("test")
        clock["t"] = datetime(2026, 11, 30, 17, 0, tzinfo=ny)
        assert asyncio.run(d.tick()) is None
        killswitch.release()
        cfg.stocks.enabled = False
        assert asyncio.run(d.tick()) is None
    finally:
        desk.daily, desk.check_alerts = orig
    assert calls == ["alerts", "daily"]


def test_risk_pct_is_bounded():
    from tandem.config import StocksCfg
    with pytest.raises(ValueError):
        StocksCfg(risk_pct=5)


def test_stocks_api_and_cli(tmp_path, capsys):
    from fastapi.testclient import TestClient
    from tandem import cli, config
    from tandem.web.app import create_app, token
    c0 = make_cfg(tmp_path, {})
    config.save(c0)
    conn = db.connect(embed_dim=4)
    c = TestClient(create_app(conn))
    c.headers["X-Tandem-Token"] = token()
    s = c.get("/api/stocks").json()
    assert s["enabled"] is False and s["watchlist"] == [] and s["regime"]["label"] == "unknown"
    assert c.post("/api/stocks/watchlist", json={"symbol": "nvda"}).json() == {"watchlist": ["NVDA"]}
    assert c.post("/api/stocks/watchlist", json={"symbol": "rm -rf"}).status_code == 400
    data.store(conn, "NVDA", with_pullback(trend()))
    data.store(conn, "SPY", trend(step=0.001, rng=0.01))
    s = c.get("/api/stocks").json()
    assert s["regime"]["label"] == "risk on" and s["rows"][0]["symbol"] == "NVDA"
    assert any(x["trade"] for x in s["rows"][0]["setups"])
    aid = c.post("/api/stocks/alerts", json={"symbol": "NVDA", "op": "above", "price": 200}).json()["id"]
    assert c.post("/api/stocks/alerts", json={"symbol": "NVDA", "op": "up", "price": 1}).status_code == 400
    assert c.post(f"/api/stocks/alerts/{aid}/delete").json() == {"deleted": True}
    assert c.post(f"/api/stocks/alerts/{aid}/delete").status_code == 404
    assert c.post("/api/stocks/enable", json={"enabled": True}).json() == {"enabled": True}
    assert config.load().stocks.enabled is True
    sm = desk.daily_from_bars(conn, config.load())
    assert sm["entries"]
    assert c.get("/api/stocks").json()["positions"][0]["symbol"] == "NVDA"
    assert c.post("/api/stocks/reset").json() == {"reset": True}
    assert c.get("/api/stocks").json()["positions"] == []

    assert cli.main(["stocks", "add", "amd", "msft"]) == 0
    assert cli.main(["stocks", "alert", "AMD", "below", "90"]) == 0
    assert cli.main(["stocks", "alert", "AMD"]) == 1
    assert cli.main(["stocks", "remove", "msft"]) == 0
    assert cli.main(["stocks"]) == 0
    out = capsys.readouterr().out
    assert "watching AMD" in out and "watchlist   AMD, NVDA" in out and "Paper trading only" in out
    assert cli.main(["stocks", "add", "bad symbol!"]) == 1


def test_screener_agent_runs_after_the_desk(cfg, sconn):
    from tandem import spaces, tasks
    sid = spaces.create_space(sconn, "Stocks", "human:test")
    aid = spaces.create_agent(sconn, sid, "human:test", template="stocks_screener")
    assert spaces.get_agent(sconn, aid)["schedule"] == ""  # time-zone proof: no cron
    desk.add_symbol(sconn, "NVDA", "human:test")
    data.store(sconn, "NVDA", with_pullback(trend()))
    data.store(sconn, "SPY", trend(step=0.001, rng=0.01))
    sm = desk.daily_from_bars(sconn, cfg)
    assert len(sm["agents"]) == 1 and tasks.get(sconn, sm["agents"][0])["agent_id"] == aid
    assert desk.daily_from_bars(sconn, cfg).get("agents") is None  # same day again: no second run


def blowoff(n=260):
    """A stock up far above its 50-day SMA whose last bar closes back under the 10 EMA."""
    bars = trend(n, start=1.0, step=0.02)  # ends near $150
    b = [dict(x) for x in bars]
    prev = b[-2]["close"]
    b[-1].update(open=prev, high=prev * 1.01, low=prev * 0.86, close=prev * 0.88)
    return b


def test_shorts_are_off_by_default(cfg):
    r = analyze("HOT", blowoff(), cfg, None)
    assert [s["kind"] for s in r["setups"]] == ["extended"] and not r["setups"][0]["trade"]


def test_short_setup_and_its_paper_trade(cfg, sconn):
    cfg.stocks.allow_shorts = True
    r = analyze("HOT", blowoff(), cfg, None)
    s = [x for x in r["setups"] if x["kind"] == "short"][0]
    assert s["trade"] and s["stop"] > s["entry"] and s["stop"] == pytest.approx(s["entry"] * 1.03, abs=1e-3)
    t = paper.short(sconn, cfg, "HOT", 100, 103, "short", "2026-01-05", {})
    # half size: $100k x 0.75% x 0.5 = $375 risk / $3 = 125 shares (cap 250)
    assert t["qty"] == 125 and t["side"] == "sell" and paper.account(sconn, cfg)["cash"] == 112_500
    assert paper.equity(sconn, cfg, {"HOT": 100}) == pytest.approx(100_000)
    assert paper.equity(sconn, cfg, {"HOT": 90}) == pytest.approx(101_250)  # the price fell: a short gains
    out = paper.manage(sconn, cfg, "HOT", bar("2026-01-06", 99, 99.5, 90.5, 92), 95)
    assert [(x["qty"], x["price"], x["r_multiple"], x["side"]) for x in out] == [(41, 91.0, 3.0, "buy")]
    out = paper.manage(sconn, cfg, "HOT", bar("2026-01-07", 92, 97, 91.5, 96), 95)
    assert [(x["qty"], x["price"]) for x in out] == [(84, 96.0)] and paper.positions(sconn) == []
    assert paper.stats(sconn, cfg, {})["equity"] == pytest.approx(100_000 + 41 * 9 + 84 * 4)


def test_short_stop_and_gap(cfg, sconn):
    paper.short(sconn, cfg, "A", 50, 51.5, "short", "2026-01-05", {})
    out = paper.manage(sconn, cfg, "A", bar("2026-01-06", 50.5, 51.8, 50, 51), 49)
    assert out[0]["price"] == 51.5 and out[0]["r_multiple"] == -1.0 and out[0]["reason"] == "cover: stop"
    paper.short(sconn, cfg, "B", 50, 51.5, "short", "2026-01-05", {})
    out = paper.manage(sconn, cfg, "B", bar("2026-01-06", 55, 56, 54, 55), 49)
    assert out[0]["price"] == 55 and "gapped above" in out[0]["reason"]


def test_desk_opens_shorts_when_allowed(cfg, sconn):
    cfg.stocks.allow_shorts = True
    desk.add_symbol(sconn, "HOT", "human:test")
    data.store(sconn, "HOT", blowoff())
    data.store(sconn, "SPY", trend(step=0.001, rng=0.01))
    sm = desk.daily_from_bars(sconn, cfg)
    assert sm["entries"][0]["side"] == "sell" and "Shorted" in desk.summary_text(sm)
    pos = desk.snapshot(sconn, cfg)["positions"][0]
    assert pos["side"] == "short" and pos["r_now"] == 0 and pos["value"] < 0
