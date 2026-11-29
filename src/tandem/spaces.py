"""Spaces and agents.

A space (School, Dev, Life, Stocks...) groups agents, memory, connected accounts and alert rules.
An agent is standing instructions plus a tool allowlist and an optional cron schedule; each run is an
ordinary task in its space, so it climbs the same ladder, sandbox and approval rules as any other task.
Agent instructions are written by a person (or picked from a template), so they are trusted task specs.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import audit, tasks
from .auth import LOCAL, User, visible
from .db import new_id, now, row, rows

ALERT_EVENTS = ("failed", "held", "claude", "approval", "watchdog", "notify")
ACCOUNTS = ("github", "google", "linear", "notion", "composio")
MEMORY_TOOLS = ["memory_search", "memory_note"]

TEMPLATES = {
    "school_brief": {
        "name": "School deadline brief", "space": "School", "schedule": "30 6 * * 1-5", "pin_local": True,
        "accounts": ["google", "linear", "notion"],
        "tools": ["classroom_coursework", "gmail_search", "calendar_events", "linear_issues", "notion_search",
                  *MEMORY_TOOLS],
        "instructions": (
            "Make this morning's school brief.\n"
            "1. List coursework due in the next 7 days from Google Classroom.\n"
            "2. Check school emails from the last 2 days in Gmail for new deadlines, changes or teacher requests.\n"
            "3. List today's calendar events.\n"
            "4. Check open Linear issues in the School project, if any.\n"
            "Group everything by due date, mark anything due within 48 hours as URGENT, and end with a short plan "
            "for today. Read only: do not send, submit or change anything."),
    },
    "dev_watcher": {
        "name": "CI and PR watcher", "space": "Dev", "schedule": "0 */2 * * *", "pin_local": False,
        "accounts": ["github"],
        "tools": ["github_list_prs", "github_ci_runs", "github_job_log", *MEMORY_TOOLS],
        "instructions": (
            "Check my GitHub repositories.\n"
            "1. Find failing CI runs on the default branch and on open pull requests; for each, give the failing "
            "job and step and the most likely cause from the log.\n"
            "2. List pull requests waiting for my review, and mine with new review comments.\n"
            "3. Flag anything open and untouched for more than 7 days.\n"
            "Report only what changed since your last note in memory, then save a one-line note of the current "
            "state. Read only: do not push, merge or comment."),
    },
    "life_brief": {
        "name": "Daily brief", "space": "Life", "schedule": "45 7 * * *", "pin_local": True,
        "accounts": ["google", "linear", "notion"],
        "tools": ["calendar_events", "gmail_search", "linear_issues", "notion_search", *MEMORY_TOOLS],
        "instructions": (
            "Write my daily brief in under 200 words: today's calendar, emails from the last day that need a "
            "reply (who and what), Linear issues assigned to me that are due this week, and anything in memory "
            "I asked to be reminded about. Read only: do not send or change anything."),
    },
    "stocks_screener": {
        # no cron: the stock desk starts it after each new trading day, whatever your time zone
        "name": "Stocks screener", "space": "Stocks", "schedule": "", "pin_local": False,
        "accounts": [],
        "tools": ["stocks_snapshot", *MEMORY_TOOLS],
        "instructions": (
            "Read today's screen and paper account with stocks_snapshot. Write a short note: the market condition, "
            "the three best setups with their entry and stop levels and why they qualify, each open paper position "
            "with its R and the next exit rule that applies, and what to watch tomorrow. Paper trading only; say "
            "that this is not investment advice."),
    },
    # Starters below need no connected account, so a fresh space works right away.
    "study_plan": {
        "name": "Study planner", "space": "School", "schedule": "0 18 * * 0", "pin_local": True, "accounts": [],
        "tools": ["fs_list", "fs_read", "grep", *MEMORY_TOOLS],
        "instructions": (
            "Plan my study week.\n"
            "1. Search memory for exams, deadlines, subjects and anything I said I find hard.\n"
            "2. If this space has a folder, skim my notes there (newest first) for the topics in play.\n"
            "3. Make a day-by-day plan for the next 7 days: short sessions, hardest subject first, spaced review of "
            "earlier topics, and a 5-question self-quiz for each subject from my notes.\n"
            "If you find no exams or deadlines, say so and ask me to tell you them in chat, which you remember. "
            "Save a one-line memory note of the plan. Read only: do not change my files."),
    },
    "repo_check": {
        "name": "Repo health check", "space": "Dev", "schedule": "0 9 * * 1-5", "pin_local": True, "accounts": [],
        "tools": ["fs_list", "fs_read", "grep", "shell", *MEMORY_TOOLS],
        "instructions": (
            "Check the project in this space's folder. If the space has no folder, say: give the Dev space a "
            "project folder in Spaces, and stop.\n"
            "1. Run `git status --short` and `git log --oneline -5` to see what changed.\n"
            "2. Find the test command (pyproject, package.json, Makefile, Cargo.toml) and run it once.\n"
            "3. grep for TODO and FIXME added in recent work.\n"
            "Report failing tests with the most likely cause, uncommitted work, and the next three things worth "
            "doing. Compare with your last memory note and save a new one-line note. Do not edit, commit or push."),
    },
    "weekly_review": {
        "name": "Weekly review", "space": "Life", "schedule": "0 19 * * 0", "pin_local": True, "accounts": [],
        "tools": [*MEMORY_TOOLS],
        "instructions": (
            "Run my weekly review from memory: what I got done this week, what slipped, open commitments and "
            "habits I mentioned, and anything I said I was worried about. End with the three things that matter "
            "most next week and one small thing to drop. Keep it short and kind. Save a one-line memory note."),
    },
    "trade_plan": {
        "name": "Pre-market plan", "space": "Stocks", "schedule": "", "pin_local": True, "accounts": [],
        "tools": ["stocks_snapshot", *MEMORY_TOOLS],
        "instructions": (
            "Prepare today's paper-trading plan before the US open. Read the screen and paper account with "
            "stocks_snapshot. Give the market regime, at most three setups with entry, stop, size by the account's "
            "risk rule and the reason each qualifies, which open positions are near their stop or target, and one "
            "rule from my past notes I tend to break. Paper trading only; say that this is not investment advice."),
    },
}


def _valid_cron(expr: str) -> None:
    from .scheduler import cron_match
    if not expr:
        return
    try:
        if len(expr.split()) != 5:
            raise ValueError
        cron_match(expr, datetime(2026, 1, 1))
    except (ValueError, IndexError):
        raise ValueError(f"not a 5-field cron schedule: {expr!r}") from None


def _space_view(r) -> dict:
    s = dict(r)
    s["alert_events"], s["accounts"] = json.loads(s["alert_events"]), json.loads(s["accounts"])
    return s


def _agent_view(r) -> dict:
    a = dict(r)
    a["tools"] = json.loads(a["tools"])
    return a


def _vis(user: User | None) -> tuple[str, list]:
    """None = no restriction (the scheduler acting for every owner)."""
    return ("1=1", []) if user is None else visible(user)


def get_space(conn, ref: str, user: User | None = LOCAL) -> dict | None:
    w, a = _vis(user)
    r = row(conn, f"SELECT * FROM spaces WHERE (id=? OR lower(name)=lower(?)) AND archived=0 AND {w}"
                  " ORDER BY owner_id IS NULL LIMIT 1", ref, ref, *a)
    return _space_view(r) if r else None


def list_spaces(conn, user: User | None = LOCAL) -> list[dict]:
    out = []
    w, args = _vis(user)
    for r in rows(conn, f"SELECT * FROM spaces WHERE archived=0 AND {w} ORDER BY created_at", *args):
        s = _space_view(r)
        s["agents"] = [_agent_view(a) for a in rows(conn, "SELECT * FROM agents WHERE space_id=? ORDER BY created_at",
                                                     s["id"])]
        s["counts"] = dict(conn.execute("SELECT status, COUNT(*) FROM tasks WHERE space_id=? AND parent_id IS NULL"
                                        " GROUP BY status", (s["id"],)).fetchall())
        out.append(s)
    return out


def create_space(conn, name: str, actor: str, *, description: str = "", scope_dir: str | None = None,
                 alert_events: list[str] | None = None, accounts: list[str] | None = None,
                 user: User = LOCAL) -> str:
    name = name.strip()
    if not name or len(name) > 60:
        raise ValueError("a space needs a name of 1-60 characters")
    if row(conn, "SELECT 1 FROM spaces WHERE lower(name)=lower(?) AND owner_id IS ? AND archived=0", name, user.id):
        raise ValueError(f"there is already a space called {name}")
    _check(alert_events or [], ALERT_EVENTS, "alert event")
    _check(accounts or [], ACCOUNTS, "account")
    if scope_dir:
        from pathlib import Path
        p = Path(scope_dir).expanduser()
        if not p.is_dir():
            raise ValueError(f"not a folder: {scope_dir}")
        scope_dir = str(p.resolve())
    sid = new_id()
    conn.execute("INSERT INTO spaces (id, name, description, scope_dir, alert_events, accounts, owner_id, created_at)"
                 " VALUES (?,?,?,?,?,?,?,?)", (sid, name, description[:500], scope_dir,
                                               json.dumps(alert_events or []), json.dumps(accounts or []), user.id,
                                               now()))
    audit.log(conn, actor, "space_created", {"space": sid, "name": name, "accounts": accounts or []})
    return sid


def update_space(conn, space_id: str, actor: str, user: User | None = LOCAL, **fields) -> None:
    s = get_space(conn, space_id, user)
    if not s:
        raise ValueError("no such space")
    sets = {}
    if fields.get("alert_events") is not None:
        _check(fields["alert_events"], ALERT_EVENTS, "alert event")
        sets["alert_events"] = json.dumps(fields["alert_events"])
    if fields.get("accounts") is not None:
        _check(fields["accounts"], ACCOUNTS, "account")
        sets["accounts"] = json.dumps(fields["accounts"])
    if fields.get("description") is not None:
        sets["description"] = fields["description"][:500]
    if sets:
        conn.execute(f"UPDATE spaces SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), s["id"]))
        audit.log(conn, actor, "space_updated", {"space": s["id"], **{k: fields[k] for k in sets}})


def archive_space(conn, space_id: str, actor: str, user: User | None = LOCAL) -> None:
    """Archive, never delete: tasks, memories and the audit trail keep pointing at it."""
    s = get_space(conn, space_id, user)
    if not s:
        raise ValueError("no such space")
    conn.execute("UPDATE spaces SET archived=1 WHERE id=?", (s["id"],))
    conn.execute("UPDATE agents SET enabled=0 WHERE space_id=?", (s["id"],))
    audit.log(conn, actor, "space_archived", {"space": s["id"]})


def _check(values, allowed, what) -> None:
    bad = [v for v in values if v not in allowed]
    if bad:
        raise ValueError(f"unknown {what}: {', '.join(bad)} (choose from {', '.join(allowed)})")


def get_agent(conn, ref: str, user: User | None = LOCAL) -> dict | None:
    if len(ref or "") < 6:
        return None
    w, a = _vis(user)
    w = w.replace("owner_id", "s.owner_id")
    found = rows(conn, f"SELECT a.* FROM agents a JOIN spaces s ON a.space_id=s.id WHERE (a.id=? OR a.id LIKE ?) AND {w}"
                       " LIMIT 2", ref, "%" + ref, *a)
    return _agent_view(found[0]) if len(found) == 1 else None


def create_agent(conn, space_id: str, actor: str, *, template: str = "", name: str = "", instructions: str = "",
                 tools: list[str] | None = None, schedule: str | None = None, pin_local: bool | None = None,
                 notify: bool = True, user: User | None = LOCAL) -> str:
    """From a template (fields you pass override it) or from scratch."""
    s = get_space(conn, space_id, user)
    if not s:
        raise ValueError("no such space")
    t = TEMPLATES.get(template) if template else {}
    if template and not t:
        raise ValueError(f"unknown template {template!r} (choose from {', '.join(TEMPLATES)})")
    name = (name or t.get("name", "")).strip()
    instructions = (instructions or t.get("instructions", "")).strip()
    if not name or not instructions:
        raise ValueError("an agent needs a name and instructions")
    schedule = (t.get("schedule", "") if schedule is None else schedule).strip()
    _valid_cron(schedule)
    tools = list(t.get("tools", []) if tools is None else tools)
    pin = t.get("pin_local", False) if pin_local is None else pin_local
    aid = new_id()
    try:
        conn.execute("INSERT INTO agents (id, space_id, name, instructions, tools, schedule, template, pin_local,"
                     " notify, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (aid, s["id"], name[:80], instructions[:8000], json.dumps(tools), schedule, template, int(pin),
                      int(notify), now()))
    except Exception as e:
        if "UNIQUE" in str(e):
            raise ValueError(f"{s['name']} already has an agent called {name}") from None
        raise
    if t.get("accounts"):  # a template's accounts join the space's list
        update_space(conn, s["id"], actor, user, accounts=sorted(set(s["accounts"]) | set(t["accounts"])))
    audit.log(conn, actor, "agent_created", {"agent": aid, "space": s["id"], "name": name, "template": template,
                                             "tools": tools, "schedule": schedule, "pin_local": pin})
    return aid


def update_agent(conn, agent_id: str, actor: str, user: User | None = LOCAL, **fields) -> None:
    a = get_agent(conn, agent_id, user)
    if not a:
        raise ValueError("no such agent")
    sets = {}
    if fields.get("schedule") is not None:
        _valid_cron(fields["schedule"].strip())
        sets["schedule"] = fields["schedule"].strip()
    if fields.get("instructions") is not None:
        if not fields["instructions"].strip():
            raise ValueError("instructions can't be empty")
        sets["instructions"] = fields["instructions"].strip()[:8000]
    if fields.get("tools") is not None:
        sets["tools"] = json.dumps(list(fields["tools"]))
    for k in ("enabled", "pin_local", "notify"):
        if fields.get(k) is not None:
            sets[k] = int(bool(fields[k]))
    if sets:
        conn.execute(f"UPDATE agents SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), a["id"]))
        audit.log(conn, actor, "agent_updated", {"agent": a["id"], **{k: fields[k] for k in sets}})


def delete_agent(conn, agent_id: str, actor: str, user: User | None = LOCAL) -> None:
    a = get_agent(conn, agent_id, user)
    if not a:
        raise ValueError("no such agent")
    conn.execute("DELETE FROM agents WHERE id=?", (a["id"],))
    audit.log(conn, actor, "agent_deleted", {"agent": a["id"], "name": a["name"]})


def run_agent(conn, agent_id: str, actor: str, user: User | None = LOCAL) -> str:
    """One run = one task in the agent's space, limited to the agent's tools, owned by the space's owner."""
    a = get_agent(conn, agent_id, user)
    if not a:
        raise ValueError("no such agent")
    s = row(conn, "SELECT * FROM spaces WHERE id=?", a["space_id"])
    spec = f"You are the {a['name']} agent in the {s['name']} space.\n\n{a['instructions']}"
    tid = tasks.create(conn, spec, title=f"{a['name']} ({s['name']})", source="agent", scope_dir=s["scope_dir"],
                       pin_local=bool(a["pin_local"]), space_id=a["space_id"], agent_id=a["id"],
                       tools=a["tools"] or None, owner_id=s["owner_id"], actor=actor)
    conn.execute("UPDATE agents SET last_run_at=? WHERE id=?", (now(), a["id"]))
    return tid


def due_agents(conn, dt: datetime) -> list[dict]:
    from .scheduler import cron_match
    out = []
    for r in rows(conn, "SELECT a.* FROM agents a JOIN spaces s ON a.space_id=s.id WHERE a.enabled=1 AND s.archived=0"
                        " AND a.schedule != ''"):
        try:
            if cron_match(r["schedule"], dt):
                out.append(_agent_view(r))
        except (ValueError, IndexError):
            continue
    return out


def space_events(conn, space_id: str | None) -> list[str] | None:
    """The space's own alert rules, or None to use the global ones."""
    if not space_id:
        return None
    r = row(conn, "SELECT alert_events FROM spaces WHERE id=?", space_id)
    ev = json.loads(r[0]) if r else []
    return ev or None


def space_accounts(conn, space_id: str | None) -> list[str] | None:
    """Accounts the space may use, or None (no space) for every configured account."""
    if not space_id:
        return None
    r = row(conn, "SELECT accounts FROM spaces WHERE id=?", space_id)
    return json.loads(r[0]) if r else []
