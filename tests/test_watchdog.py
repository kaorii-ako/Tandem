import asyncio
import json
from types import SimpleNamespace

from evals.harness import make_cfg
from tandem import db, tasks
from tandem.agent.loop import start_run
from tandem.router import Route
from tandem.watchdog import Watchdog, failed_units, mem_available_pct


def make(tmp_path, up=True, mem=50.0, units=(), **wcfg):
    conn = db.connect(tmp_path / "w.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})
    for k, v in wcfg.items():
        setattr(cfg.watchdog, k, v)
    state = {"up": up, "restarts": 0}

    async def probe(c):
        return state["up"]

    def restart(c):
        state["restarts"] += 1
        state["up"] = state.get("restart_fixes", False)
    w = Watchdog(SimpleNamespace(cfg=cfg, conn=conn), probe=probe, mem=lambda: mem, units=lambda: list(units),
                 restart=restart)
    return w, conn, cfg, state


def alerts(conn):
    return [json.loads(r["data"]) for r in conn.execute("SELECT data FROM audit_log WHERE event='watchdog_alert' ORDER BY id")]


def test_quiet_when_healthy(tmp_path):
    w, conn, cfg, _ = make(tmp_path)
    assert asyncio.run(w.tick()) == [] and alerts(conn) == []


def test_alerts_once_and_on_recovery(tmp_path):
    w, conn, cfg, state = make(tmp_path, up=False, mem=2.0, units=["backup.service"], min_free_disk_gb=1e9)
    keys = asyncio.run(w.tick())
    assert set(keys) == {"disk", "memory", "model", "unit:backup.service"}
    assert asyncio.run(w.tick()) == []  # still broken: no repeat
    state["up"] = True
    w.mem = lambda: 60.0
    w.units = lambda: []
    cfg.watchdog.min_free_disk_gb = 0
    assert set(asyncio.run(w.tick())) == {"disk:ok", "memory:ok", "model:ok", "unit:backup.service:ok"}
    assert any("Recovered" in a["message"] for a in alerts(conn))
    # a fresh watchdog (daemon restart) remembers nothing is open
    w2 = Watchdog(w.d, probe=w.probe, mem=w.mem, units=w.units)
    assert asyncio.run(w2.tick()) == []


def test_managed_model_is_restarted(tmp_path):
    w, conn, cfg, state = make(tmp_path, up=False)
    cfg.local.managed = True
    state["restart_fixes"] = True
    assert asyncio.run(w.tick()) == []  # fixed itself: no open problem
    assert state["restarts"] == 1
    assert "restarted" in alerts(conn)[-1]["message"]
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='model_restarted'").fetchone()[0] == 1

    state["up"], state["restart_fixes"] = False, False
    assert asyncio.run(w.tick()) == ["model"]
    assert "still isn't answering" in alerts(conn)[-1]["message"]


def test_no_restart_for_servers_you_run(tmp_path):
    w, conn, cfg, state = make(tmp_path, up=False)
    assert asyncio.run(w.tick()) == ["model"] and state["restarts"] == 0


def test_stuck_task(tmp_path):
    w, conn, cfg, _ = make(tmp_path, stuck_minutes=30)
    tid = tasks.create(conn, "slow one")
    tasks.set_status(conn, tid, "running")
    rid = start_run(SimpleNamespace(conn=conn), tasks.get(conn, tid), Route("run", 1, "local", "m", "r"))
    assert asyncio.run(w.tick()) == []
    conn.execute("UPDATE runs SET started_at='2000-01-01T00:00:00.000+00:00' WHERE id=?", (rid,))
    assert asyncio.run(w.tick()) == [f"stuck:{tid}"]
    assert "slow one" in alerts(conn)[-1]["message"]


def test_disabled(tmp_path):
    w, conn, cfg, _ = make(tmp_path, up=False, enabled=False)
    assert asyncio.run(w.tick()) == []


def test_real_probes_do_not_crash():
    pct = mem_available_pct()
    assert pct is None or 0 <= pct <= 100
    assert isinstance(failed_units(), list)


def test_alert_reads_well_as_a_dm(tmp_path):
    from tandem.notify import describe
    w, conn, cfg, _ = make(tmp_path, mem=1.0)
    asyncio.run(w.tick())
    r = conn.execute("SELECT * FROM audit_log WHERE event='watchdog_alert'").fetchone()
    kind, key, title, text = describe(conn, r)
    assert kind == "watchdog" and key == "watchdog:memory:memory" and title == "Tandem: memory" and "1%" in text
