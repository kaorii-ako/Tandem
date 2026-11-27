import sqlite3

import pytest

from tandem import audit, cli, db, killswitch, tasks


def test_schema_and_audit_chain(conn):
    tid = tasks.create(conn, "do a thing", tags=["x"])
    audit.log(conn, "daemon", "test", {"a": 1}, task_id=tid)
    assert audit.verify(conn) == (True, None)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_log SET data='{}'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_log")


def test_audit_detects_tampering(conn):
    audit.log(conn, "daemon", "a")
    audit.log(conn, "daemon", "b")
    conn.execute("DROP TRIGGER audit_no_update")  # an attacker with file access
    conn.execute("UPDATE audit_log SET data='{\"x\":1}' WHERE id=1")
    assert audit.verify(conn) == (False, 1)


def test_pin_local_is_sticky(conn):
    tid = tasks.create(conn, "secret", pin_local=True)
    with pytest.raises(sqlite3.IntegrityError, match="sticky"):
        conn.execute("UPDATE tasks SET pin_local=0 WHERE id=?", (tid,))


def test_untrusted_cannot_become_procedural(conn):
    with pytest.raises(sqlite3.IntegrityError, match="procedural"):
        conn.execute("INSERT INTO memories (id,kind,content,source_type,source_ref,untrusted,created_at)"
                     " VALUES ('m','procedural','x','web','http://e',1,'t')")


def test_approval_only_human(conn):
    tid = tasks.create(conn, "x")
    conn.execute("INSERT INTO runs (id,task_id,attempt,provider,model,route_reason,started_at)"
                 " VALUES ('r',?,1,'local','m','test','t')", (tid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO approvals (id,run_id,tool,args,risk_tier,status,decided_by,created_at)"
                     " VALUES ('a','r','email_send','{}','external','approved','agent:r','t')")


def test_cli_run_status_kill(capsys):
    assert cli.main(["run", "hello", "--tag", "t"]) == 1  # no local model configured yet
    assert "tandem init" in capsys.readouterr().out
    assert cli.main(["kill", "--reason", "test"]) == 0
    assert killswitch.engaged()
    with pytest.raises(killswitch.Killed):
        killswitch.check()
    cli.main(["status"])
    assert "ENGAGED" in capsys.readouterr().out
    cli.main(["kill", "--release"])
    assert not killswitch.engaged()
    assert cli.main(["audit", "--verify"]) == 0


def test_schema_init_idempotent(tandem_home):
    p = tandem_home / "x.db"
    db.connect(p)
    db.connect(p)  # second open must not re-run the schema
