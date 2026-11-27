"""tandem CLI. argparse, one function per command, no framework."""
from __future__ import annotations

import argparse
import json
import sys

from . import audit, config, db, killswitch, tasks
from .tasks import short


def _conn(cfg=None):
    cfg = cfg or config.load()
    return db.connect(embed_dim=cfg.local.embed_dim)


def cmd_run(a) -> int:
    conn = _conn()
    tid = tasks.create(conn, a.spec, title=a.title, scope_dir=a.scope, tags=a.tag,
                       verify=a.verify, pin_local=a.pin_local)
    print(f"queued task {short(tid)}")
    return 0


def cmd_status(a) -> int:
    cfg = config.load()
    conn = _conn(cfg)
    pid = killswitch.daemon_pid()
    print(f"daemon      {'running (pid %d)' % pid if pid else 'not running'}")
    print(f"kill switch {'ENGAGED' if killswitch.engaged() else 'off'}")
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall())
    print("tasks       " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "none"))
    return 0


def cmd_kill(a) -> int:
    conn = _conn()
    if a.release:
        killswitch.release()
        audit.log(conn, "human:cli", "kill_released", {})
        print("kill switch released")
    else:
        killswitch.engage(a.reason)
        audit.log(conn, "human:cli", "kill_engaged", {"reason": a.reason})
        print("kill switch ENGAGED - all agents halted. Release with: tandem kill --release")
    return 0


def cmd_audit(a) -> int:
    conn = _conn()
    if a.verify:
        ok, bad = audit.verify(conn)
        print("audit chain ok" if ok else f"audit chain BROKEN at entry {bad}")
        return 0 if ok else 1
    for r in audit.tail(conn, a.n):
        print(f"{r['ts'][:19]} {r['actor']:<16} {r['event']:<18} {short(r['task_id'])} {r['data'][:120]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tandem", description="Local models do the legwork. Claude steps in when it matters.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("run", help="run a task")
    s.add_argument("spec")
    s.add_argument("--title")
    s.add_argument("--scope", help="directory the task works in")
    s.add_argument("--tag", action="append", default=[])
    s.add_argument("--verify", help="command that must exit 0 for success, e.g. 'pytest -q'")
    s.add_argument("--pin-local", action="store_true", help="never send anything from this task to Claude")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("status", help="daemon, kill switch, tasks, spend")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("kill", help="halt all agents now")
    s.add_argument("--release", action="store_true")
    s.add_argument("--reason", default="")
    s.set_defaults(fn=cmd_kill)

    s = sub.add_parser("audit", help="show or verify the audit log")
    s.add_argument("-n", type=int, default=20)
    s.add_argument("--verify", action="store_true")
    s.set_defaults(fn=cmd_audit)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
