import asyncio
import time

from evals.harness import make_cfg
from tandem import killswitch, tasks
from tandem.daemon import Daemon
from tandem.models import fake


def make_daemon(conn, tmp_path, local, claude=None, delay=0.0, **cfgkw):
    cfg = make_cfg(tmp_path, cfgkw)
    cfg.daemon.concurrency = cfgkw.get("concurrency", 5)
    clients = {"local": fake.FakeClient(local, delay=delay), "claude": fake.FakeClient(claude or [fake.say("ok")])}
    return Daemon(cfg, conn, clients, poll_s=0.05), clients


async def until(pred, timeout=5.0):
    t0 = time.monotonic()
    while not pred():
        if time.monotonic() - t0 > timeout:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)


def test_daemon_runs_queued_tasks(conn, tmp_path):
    d, _ = make_daemon(conn, tmp_path, [fake.finish("done")])
    ids = [tasks.create(conn, f"task {i}") for i in range(3)]

    async def go():
        stop = asyncio.Event()
        t = asyncio.create_task(d.run(stop))
        await until(lambda: all(tasks.get(conn, i)["status"] == "done" for i in ids))
        stop.set()
        await t
    asyncio.run(go())


def test_kill_switch_halts_five_busy_agents_under_a_second(conn, tmp_path):
    d, clients = make_daemon(conn, tmp_path, [fake.finish("never")], delay=30)
    ids = [tasks.create(conn, f"busy {i}") for i in range(5)]

    async def go():
        stop = asyncio.Event()
        t = asyncio.create_task(d.run(stop))
        await until(lambda: len(clients["local"].calls) == 5)  # all five mid model call
        t0 = time.perf_counter()
        killswitch.engage("test")  # what `tandem kill` does from another process
        d._on_signal()             # ...plus the signal it sends
        await until(lambda: not d.running, timeout=1.0)
        elapsed = time.perf_counter() - t0
        assert elapsed < 1.0, elapsed
        # nothing new starts while engaged
        tasks.create(conn, "after kill")
        await asyncio.sleep(0.3)
        assert not d.running
        stop.set()
        await t
    asyncio.run(go())
    assert all(tasks.get(conn, i)["status"] == "cancelled" for i in ids)
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE status='killed'").fetchone()[0] == 5


def test_kill_file_alone_halts_within_poll(conn, tmp_path):
    d, clients = make_daemon(conn, tmp_path, [fake.finish("never")], delay=30)
    tid = tasks.create(conn, "busy")

    async def go():
        stop = asyncio.Event()
        t = asyncio.create_task(d.run(stop))
        await until(lambda: clients["local"].calls)
        killswitch.engage("file only")  # signal lost: the poll still catches it
        await until(lambda: not d.running, timeout=1.0)
        killswitch.release()
        stop.set()
        await t
    asyncio.run(go())
    assert tasks.get(conn, tid)["status"] == "cancelled"


def test_runaway_loop_is_stopped(conn, tmp_path):
    from evals.harness import run_def
    d = {"spec": "list forever", "local": [{"call": "fs_list", "args": {"path": "."}}],
         "claude": [{"call": "fs_list", "args": {"path": "."}}], "max_steps": 50}
    r = asyncio.run(run_def(d, tmp_path))
    assert r["status"] == "failed"
    assert [x["fail_signal"] for x in r["runs"]] == ["loop_detected"] * 3
    assert all(x["steps"] <= 3 for x in r["runs"])  # caught on the third identical call


def test_step_limit(conn, tmp_path):
    from evals.harness import run_def
    paths = [{"call": "fs_list", "args": {"path": f"p{i}"}} for i in range(20)]
    d = {"spec": "wander", "local": paths, "claude": paths, "max_steps": 4}
    r = asyncio.run(run_def(d, tmp_path))
    assert r["runs"][0]["fail_signal"] == "step_limit"


def test_crash_recovery_requeues(conn, tmp_path):
    d, _ = make_daemon(conn, tmp_path, [fake.finish("ok")])
    tid = tasks.create(conn, "was running")
    tasks.set_status(conn, tid, "running")
    d.recover()
    assert tasks.get(conn, tid)["status"] == "queued"


def test_held_tasks_resume_when_claude_returns(conn, tmp_path):
    d, _ = make_daemon(conn, tmp_path, [fake.finish("ok")])
    tid = tasks.create(conn, "needs claude")
    tasks.set_status(conn, tid, "held_for_claude", "needs Claude but offline")
    capped = tasks.create(conn, "too pricey")
    tasks.set_status(conn, capped, "held_for_claude", "over budget: per-task cap $0.50")
    assert asyncio.run(d.requeue_held()) == 1
    assert tasks.get(conn, tid)["status"] == "queued"
    assert tasks.get(conn, capped)["status"] == "held_for_claude"


def test_one_failing_pass_does_not_stop_the_daemon_for_good(conn, tmp_path):
    d, _ = make_daemon(conn, tmp_path, [fake.finish("done")])
    real, fails = d._spawn, iter([True])

    def flaky():
        if next(fails, False):
            raise OSError("database or disk is full")
        real()
    d._spawn = flaky
    tid = tasks.create(conn, "after a hiccup")

    async def go():
        stop = asyncio.Event()
        t = asyncio.create_task(d.run(stop))
        await until(lambda: tasks.get(conn, tid)["status"] == "done")
        stop.set()
        await t
    asyncio.run(go())
    assert conn.execute("SELECT count(*) FROM audit_log WHERE event='daemon_error'").fetchone()[0] == 1
