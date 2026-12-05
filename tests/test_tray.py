"""The tray icon's text and which changes become desktop notifications."""
from tandem.system.tray import news, summary


def s(approvals=0, quiet=False, **counts):
    return {"approvals": approvals, "quiet": quiet, "counts": counts, "running": 0, "killed": False}


def test_summary():
    assert summary(None) == "Tandem isn't running"
    assert summary({"killed": True}) == "Stopped (kill switch on)"
    assert summary({"running": 2}) == "2 agents working"
    assert summary({"running": 0}) == "Idle"


def test_only_new_approvals_and_finished_tasks_notify():
    assert news(None, s(approvals=3)) == []  # nothing on the first look
    assert [t for t, *_ in news(s(), s(approvals=1, done=1, failed=0))] == ["Tandem needs your OK", "Task finished"]
    assert news(s(approvals=2, done=5), s(approvals=1, done=5)) == []
    assert [t for t, *_ in news(s(done=1), s(done=1, failed=2, held_for_claude=1))] == ["Task failed", "Task needs Claude"]


def test_quiet_hours_hold_notifications():
    assert news(s(), s(approvals=1, done=1, quiet=True)) == []


def test_status_reports_quiet_hours(tmp_path, conn):
    from fastapi.testclient import TestClient

    from evals.harness import make_cfg
    from tandem import config
    from tandem.web.app import create_app, token
    cfg = make_cfg(tmp_path, {})
    cfg.proactive.quiet_hours = "00:00-23:59"
    config.save(cfg)
    c = TestClient(create_app(conn))
    c.headers["X-Tandem-Token"] = token()
    assert c.get("/api/status").json()["quiet"] is True
