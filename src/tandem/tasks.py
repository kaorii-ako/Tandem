"""Task rows: create, read, update. Status changes are audited."""
from __future__ import annotations

import json
from pathlib import Path

from . import audit
from .db import new_id, now, row, rows

CLAUDE_OK = "claude_ok"  # same value as models.gateway.CLAUDE_OK


def create(conn, spec: str, *, title: str | None = None, source: str = "cli",
           scope_dir: str | None = None, tags: list[str] | None = None,
           verify: str | None = None, inputs: list | None = None,
           output_schema: dict | None = None, pin_local: bool = False,
           max_level: str = "L2", parent_id: str | None = None,
           budget_usd: float | None = None, max_steps: int | None = None,
           space_id: str | None = None, agent_id: str | None = None, tools: list[str] | None = None,
           owner_id: str | None = None, criteria: list[dict] | None = None, actor: str = "human:cli") -> str:
    tid = new_id()
    tags = list(tags or [])
    if CLAUDE_OK in tags and not (actor.startswith("human:") or actor == "planner"):
        tags.remove(CLAUDE_OK)  # only a person grants Claude; team steps inherit it from their root
    scope = str(Path(scope_dir).expanduser().resolve()) if scope_dir else None
    ts = now()
    conn.execute(
        "INSERT INTO tasks (id,title,spec,inputs,source,scope_dir,tags,verify,output_schema,"
        "pin_local,max_level,parent_id,budget_usd,max_steps,space_id,agent_id,tools,owner_id,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, title or spec.strip().splitlines()[0][:80], spec, json.dumps(inputs or []), source,
         scope, json.dumps(tags or []), verify, json.dumps(output_schema) if output_schema else None,
         int(pin_local), max_level, parent_id, budget_usd, max_steps, space_id, agent_id,
         json.dumps(tools) if tools is not None else None, owner_id, ts, ts))
    if criteria:
        conn.execute("UPDATE tasks SET criteria=? WHERE id=?", (json.dumps(criteria), tid))
    audit.log(conn, actor, "task_created", {"title": title, "source": source, "scope_dir": scope,
                                            "tags": tags or [], "pin_local": pin_local, "space": space_id,
                                            "agent": agent_id, "owner": owner_id}, task_id=tid)
    return tid


def get(conn, task_id: str) -> dict | None:
    r = row(conn, "SELECT * FROM tasks WHERE id=?", task_id)
    if not r:
        return None
    t = dict(r)
    t["tags"] = json.loads(t["tags"])
    t["inputs"] = json.loads(t["inputs"])
    t["output_schema"] = json.loads(t["output_schema"]) if t["output_schema"] else None
    t["tools"] = json.loads(t["tools"]) if t.get("tools") else None
    t["owner_admin"] = True  # the local user / system
    if t.get("owner_id"):
        u = row(conn, "SELECT is_admin FROM users WHERE id=?", t["owner_id"])
        t["owner_admin"] = bool(u and u["is_admin"])
    t["space_accounts"] = None  # no space: every connected account
    if t.get("space_id"):
        s = row(conn, "SELECT accounts FROM spaces WHERE id=?", t["space_id"])
        t["space_accounts"] = json.loads(s[0]) if s else []
    return t


def set_status(conn, task_id: str, status: str, result: str | None = None, actor: str = "daemon") -> None:
    conn.execute("UPDATE tasks SET status=?, result=COALESCE(?, result), updated_at=? WHERE id=?",
                 (status, result, now(), task_id))
    audit.log(conn, actor, "task_status", {"status": status, "result": (result or "")[:500]}, task_id=task_id)


def pin(conn, task_id: str, reason: str) -> None:
    """Sticky: a DB trigger refuses to unpin."""
    conn.execute("UPDATE tasks SET pin_local=1, updated_at=? WHERE id=?", (now(), task_id))
    audit.log(conn, "router", "task_pinned_local", {"reason": reason}, task_id=task_id)


def by_status(conn, *statuses: str) -> list[dict]:
    q = ",".join("?" * len(statuses))
    return [get(conn, r["id"]) for r in rows(conn, f"SELECT id FROM tasks WHERE status IN ({q}) ORDER BY created_at", *statuses)]


def short(id_: str | None) -> str:
    """Ids start with a timestamp, so humans see (and type) the random tail."""
    return id_[-8:] if id_ else "-"


def resolve_id(conn, table: str, ref: str) -> str:
    """Accept a full id or its short tail on the CLI."""
    assert table in {"tasks", "runs", "approvals", "proposals", "memories"}
    found = rows(conn, f"SELECT id FROM {table} WHERE id = ? OR id LIKE ? LIMIT 2", ref, "%" + ref)
    if len(found) != 1:
        raise SystemExit(f"{'no' if not found else 'ambiguous'} {table[:-1]} id: {ref}")
    return found[0]["id"]


def allow_claude(conn, task_id: str, actor: str) -> str:
    """A human says yes to Claude for one task (and its team steps). Held work goes back to the queue.
    Returns the id of the task that was requeued (the team root for a step), or "" if nothing was held."""
    if not actor.startswith("human:"):
        raise PermissionError("only a human can allow Claude")
    t = get(conn, task_id)
    if not t:
        raise ValueError(f"no task {task_id}")
    if t["pin_local"]:
        raise ValueError("this task is pinned local: Claude never sees it")
    targets = [t] + [get(conn, r["id"]) for r in rows(conn, "SELECT id FROM tasks WHERE parent_id=?", task_id)]
    for x in targets:
        if CLAUDE_OK not in x["tags"] and not x["pin_local"]:
            conn.execute("UPDATE tasks SET tags=?, updated_at=? WHERE id=?",
                         (json.dumps(x["tags"] + [CLAUDE_OK]), now(), x["id"]))
    audit.log(conn, actor, "claude_allowed", {"steps": len(targets) - 1}, task_id=task_id)
    root = get(conn, t["parent_id"]) if t["parent_id"] else t
    if root["status"] == "held_for_claude" or t["status"] == "held_for_claude":
        if t["parent_id"] and t["status"] == "held_for_claude":
            set_status(conn, t["id"], "queued", "Claude allowed", actor=actor)
        set_status(conn, root["id"], "queued", "Claude allowed; resuming", actor=actor)
        return root["id"]
    return ""
