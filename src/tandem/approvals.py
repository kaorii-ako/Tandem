"""Approval queue. L2 actions wait here for a human; agents have no way to decide them."""
from __future__ import annotations

import asyncio
import time

from . import audit, killswitch
from .db import dumps, new_id, now, row, rows


def request(conn, run_id: str, task_id: str, tool: str, args: dict, tier: str,
            rationale: str = "", tainted: bool = False) -> str:
    aid = new_id()
    conn.execute("INSERT INTO approvals (id,run_id,tool,args,risk_tier,rationale,tainted,created_at)"
                 " VALUES (?,?,?,?,?,?,?,?)", (aid, run_id, tool, dumps(args), tier, rationale[:2000], int(tainted), now()))
    audit.log(conn, f"agent:{run_id}", "approval_requested", {"approval": aid, "tool": tool, "args": args,
                                                               "tainted": tainted}, task_id=task_id, run_id=run_id)
    return aid


def decide(conn, approval_id: str, approve: bool, actor: str, note: str = "") -> str:
    if not actor.startswith("human:"):
        raise PermissionError("only a human can decide an approval")
    status = "approved" if approve else "rejected"
    cur = conn.execute("UPDATE approvals SET status=?, decided_by=?, note=?, decided_at=? WHERE id=? AND status='pending'",
                       (status, actor, note, now(), approval_id))
    if cur.rowcount != 1:
        raise ValueError(f"approval {approval_id} is not pending")
    r = row(conn, "SELECT a.run_id, r.task_id FROM approvals a JOIN runs r ON a.run_id=r.id WHERE a.id=?", approval_id)
    audit.log(conn, actor, "approval_decided", {"approval": approval_id, "status": status, "note": note},
              task_id=r["task_id"], run_id=r["run_id"])
    return status


async def wait(conn, approval_id: str, timeout_s: float, poll_s: float = 0.25) -> tuple[str, str]:
    """Block (asynchronously) until a human decides or the request expires."""
    deadline = time.monotonic() + timeout_s
    while True:
        killswitch.check()
        r = row(conn, "SELECT status, note FROM approvals WHERE id=?", approval_id)
        if r["status"] != "pending":
            return r["status"], r["note"] or ""
        if time.monotonic() > deadline:
            conn.execute("UPDATE approvals SET status='expired', decided_by='system:timeout', decided_at=?"
                         " WHERE id=? AND status='pending'", (now(), approval_id))
            audit.log(conn, "daemon", "approval_expired", {"approval": approval_id})
            return "expired", ""
        await asyncio.sleep(poll_s)


def pending(conn, user=None) -> list[dict]:
    """Pending approvals; with a user, only those on tasks that user may see."""
    from .auth import visible
    where, args = ("1=1", []) if user is None else visible(user, "t.owner_id")
    return [dict(r) for r in rows(conn, "SELECT a.*, r.task_id, t.title FROM approvals a JOIN runs r ON a.run_id=r.id"
                                        f" JOIN tasks t ON r.task_id=t.id WHERE a.status='pending' AND {where}"
                                        " ORDER BY a.created_at", *args)]
