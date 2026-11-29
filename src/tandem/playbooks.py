"""Playbooks: saved prompts, per owner and (optionally) per space, run as /name from the composer.

A playbook is text the person wrote or saved from their own message, so it is a trusted task spec, exactly
like typing it again. Three examples ship switched off.
"""
from __future__ import annotations

import json
import re
import threading

from . import audit
from .auth import User, can_see, visible
from .db import kv_get, kv_set, new_id, now, row, rows, tx

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
RESERVED = {"new", "tasks", "approvals", "stocks", "models", "memory", "spaces", "settings", "account", "claude",
            "stop", "today", "analyze", "compare", "watchlist", "journal", "repo", "ci", "pr", "review", "about",
            "activity", "help", "shortcuts"}
EXAMPLES = [
    ("standup", "Write my standup for today: what I finished yesterday, what I'm doing today and anything "
                "blocking me, from my recent tasks and open issues. Three short lists."),
    ("weekly-review", "Do my weekly review: what moved this week toward my goals, what slipped, and the three "
                      "most important things for next week. Use only my tasks, calendar and issues."),
    ("plan-day", "Plan my day from today's calendar and what's due in the next three days. Keep it under 150 words."),
]


def _view(r) -> dict:
    p = dict(r)
    p["criteria"] = json.loads(p["criteria"] or "[]")
    p["enabled"], p["example"] = bool(p["enabled"]), bool(p["example"])
    return p


_SEED_LOCK = threading.Lock()  # two first requests at once (the app loads playbooks on start and on a space switch)


def seed_examples(conn, user: User) -> None:
    key = f"playbooks.seeded.{user.id or 'local'}"
    if kv_get(conn, key):
        return
    with _SEED_LOCK:
        if kv_get(conn, key):
            return
        ts = now()
        for name, text in EXAMPLES:
            conn.execute("INSERT INTO playbooks (id, owner_id, space_id, name, text, enabled, example, created_at,"
                         " updated_at) VALUES (?,?,NULL,?,?,0,1,?,?)", (new_id(), user.id, name, text, ts, ts))
        kv_set(conn, key, "1")


def listing(conn, user: User, space_id: str | None = None) -> list[dict]:
    seed_examples(conn, user)
    w, a = visible(user)
    sql = f"SELECT * FROM playbooks WHERE {w}"
    if space_id:
        sql += " AND (space_id IS NULL OR space_id = ?)"
        a = [*a, space_id]
    return [_view(r) for r in rows(conn, sql + " ORDER BY name", *a)]


def get(conn, user: User, pid: str) -> dict | None:
    w, a = visible(user)  # by name, yours: two people can each have a "standup"
    r = row(conn, f"SELECT * FROM playbooks WHERE (id=? OR name=?) AND {w} ORDER BY owner_id IS ? DESC LIMIT 1",
            pid, pid, *a, user.id)
    return _view(r) if r else None


def _check_name(name: str) -> str:
    name = name.strip().lstrip("/").lower().replace(" ", "-")
    if not NAME.match(name):
        raise ValueError("a playbook name is 1-40 lowercase letters, digits or dashes, like weekly-review")
    if name in RESERVED:
        raise ValueError(f"/{name} is already a command; pick another name")
    return name


def create(conn, user: User, name: str, text: str, **kw) -> str:
    with tx(conn):  # the name check and the insert are one step, even with two requests at once
        return _create(conn, user, name, text, **kw)


def _create(conn, user: User, name: str, text: str, *, space_id: str | None = None, scope_dir: str | None = None,
           criteria: list[str] | None = None, actor: str) -> str:
    name = _check_name(name)
    if not text.strip() or len(text) > 4000:
        raise ValueError("a playbook needs 1-4000 characters of text")
    w, a = visible(user)
    if row(conn, f"SELECT 1 FROM playbooks WHERE name=? AND {w}", name, *a):
        raise ValueError(f"you already have a playbook called {name}")
    pid, ts = new_id(), now()
    conn.execute("INSERT INTO playbooks (id, owner_id, space_id, name, text, scope_dir, criteria, created_at, updated_at)"
                 " VALUES (?,?,?,?,?,?,?,?,?)", (pid, user.id, space_id, name, text.strip(), scope_dir,
                                                 json.dumps([c for c in (criteria or []) if c.strip()][:8]), ts, ts))
    audit.log(conn, actor, "playbook_created", {"playbook": pid, "name": name, "space": space_id})
    return pid


def update(conn, user: User, pid: str, *, actor: str, **fields) -> dict:
    p = get(conn, user, pid)
    if not p:
        raise LookupError("no such playbook")
    sets = {}
    if fields.get("name") is not None:
        sets["name"] = _check_name(fields["name"])
        w, a = visible(user)
        if row(conn, f"SELECT 1 FROM playbooks WHERE name=? AND id<>? AND {w}", sets["name"], p["id"], *a):
            raise ValueError(f"you already have a playbook called /{sets['name']}")
    if fields.get("text") is not None:
        if not fields["text"].strip() or len(fields["text"]) > 4000:
            raise ValueError("a playbook needs 1-4000 characters of text")
        sets["text"] = fields["text"].strip()
    if fields.get("enabled") is not None:
        sets["enabled"] = int(bool(fields["enabled"]))
    if fields.get("criteria") is not None:
        sets["criteria"] = json.dumps([c for c in fields["criteria"] if c.strip()][:8])
    if "scope_dir" in fields and fields["scope_dir"] is not None:
        sets["scope_dir"] = fields["scope_dir"] or None
    if "space_id" in fields and fields["space_id"] is not None:
        sets["space_id"] = fields["space_id"] or None
    if sets:
        conn.execute(f"UPDATE playbooks SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE id=?",
                     (*sets.values(), now(), p["id"]))
        audit.log(conn, actor, "playbook_updated", {"playbook": p["id"], "fields": sorted(sets)})
    return get(conn, user, p["id"])


def delete(conn, user: User, pid: str, actor: str) -> None:
    p = get(conn, user, pid)
    if not p:
        raise LookupError("no such playbook")
    conn.execute("DELETE FROM playbooks WHERE id=?", (p["id"],))
    audit.log(conn, actor, "playbook_deleted", {"playbook": p["id"], "name": p["name"]})
