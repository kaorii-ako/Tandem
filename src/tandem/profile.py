"""The "About you" profile: a short document only the person writes, which every agent reads.

It is stored as standing instructions (procedural memories from the human, source_ref "profile:<section>"),
so it reuses memory's rules: procedural memory can only come from a person (store.Memory.add refuses
anything else, and a database trigger refuses untrusted procedural rows). Agents have no tool that writes
procedural memory, so nothing an agent reads (a file, a web page, an email) can change the profile.

It is private by default: private memories never go to Claude. The person can choose to share it.
"""
from __future__ import annotations

from . import audit
from .auth import User
from .db import kv_get, kv_set, row, rows

SECTIONS = ("goals", "projects", "people", "preferences", "constraints")
LABELS = {"goals": "Goals", "projects": "Current projects", "people": "People who matter",
          "preferences": "Preferences", "constraints": "Constraints"}
MAX_CHARS = 1200
QUESTIONS = [  # the optional guided interview; each answer is shown back and saved only when the person confirms
    ("goals", "What are you working toward this year? One or two goals is plenty."),
    ("goals", "What would make this week a good week?"),
    ("projects", "Which projects are you in the middle of right now?"),
    ("people", "Who should agents know about (family, teachers, teammates), and what for?"),
    ("preferences", "How do you like answers: short or detailed, any tone or format?"),
    ("preferences", "When are you usually busy or offline?"),
    ("constraints", "Anything agents must never do or always check with you first?"),
]


def _ref(section: str) -> str:
    return f"profile:{section}"


def _share_key(user: User) -> str:
    return f"profile.share.{user.id or 'local'}"


def shared(conn, user: User) -> bool:
    return kv_get(conn, _share_key(user)) == "1"


def _current(conn, user: User, section: str):
    return row(conn, "SELECT * FROM memories WHERE kind='procedural' AND source_type='user' AND source_ref=?"
                     " AND superseded_by IS NULL AND owner_id IS ? ORDER BY created_at DESC LIMIT 1",
               _ref(section), user.id)


def text_of(content: str) -> str:
    return content.split(": ", 1)[1] if ": " in content else content


def get(conn, user: User) -> dict:
    out = {}
    for s in SECTIONS:
        r = _current(conn, user, s)
        out[s] = text_of(r["content"]) if r else ""
    return {"sections": out, "labels": LABELS, "shared_with_claude": shared(conn, user), "questions": QUESTIONS}


async def set_section(conn, memory, user: User, section: str, text: str, actor: str) -> dict:
    """Only the web API calls this, as the signed-in person (actor human:...)."""
    if not actor.startswith("human:"):
        raise PermissionError("only you can edit your profile")
    if section not in SECTIONS:
        raise ValueError(f"unknown section {section}")
    text = text.strip()
    if len(text) > MAX_CHARS:
        raise ValueError(f"keep each section under {MAX_CHARS} characters")
    old = _current(conn, user, section)
    if text:
        new_id = await memory.add("procedural", f"About me ({LABELS[section]}): {text}", "user", _ref(section),
                                  untrusted=False, private=not shared(conn, user), actor=actor, owner_id=user.id)
    else:
        new_id = None
    if old:
        if new_id:
            conn.execute("UPDATE memories SET superseded_by=? WHERE id=?", (new_id, old["id"]))
        else:  # cleared: retire the old row (self-reference keeps the foreign key valid and hides it)
            conn.execute("UPDATE memories SET superseded_by=id WHERE id=?", (old["id"],))
    audit.log(conn, actor, "profile_changed", {"section": section, "chars": len(text)})
    return get(conn, user)


async def set_shared(conn, memory, user: User, on: bool, actor: str) -> dict:
    """Private is sticky on a memory row, so sharing rewrites each section as a new row."""
    if not actor.startswith("human:"):
        raise PermissionError("only you can change who sees your profile")
    kv_set(conn, _share_key(user), "1" if on else "0")
    for s in SECTIONS:
        r = _current(conn, user, s)
        if r and bool(r["private"]) == on:
            await set_section(conn, memory, user, s, text_of(r["content"]), actor)
    audit.log(conn, actor, "profile_sharing", {"shared_with_claude": on})
    return get(conn, user)


def history(conn, user: User) -> list[dict]:
    return [dict(r) for r in rows(conn, "SELECT id, source_ref, created_at, superseded_by FROM memories"
                                        " WHERE source_ref LIKE 'profile:%' AND owner_id IS ? ORDER BY created_at",
                                  user.id)]
