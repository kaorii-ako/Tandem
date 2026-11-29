"""Chats (threads). Each belongs to one owner and optionally one space; the chat's context stays inside it.

Ownership follows auth.visible exactly: a person sees only their own threads (an admin also sees the
system's, which is where a single-user install keeps everything).
"""
from __future__ import annotations

from . import audit
from .auth import User, can_see, visible
from .db import new_id, now, row, rows, tx


def title_from(text: str) -> str:
    first = next((line.strip() for line in text.splitlines() if line.strip()), "New chat")
    return first[:60] + ("…" if len(first) > 60 else "")


def create(conn, user: User, title: str = "New chat", space_id: str | None = None) -> str:
    tid = new_id()
    ts = now()
    conn.execute("INSERT INTO threads (id, owner_id, title, space_id, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                 (tid, user.id, title[:80] or "New chat", space_id, ts, ts))
    return tid


def get(conn, user: User, thread_id: str) -> dict | None:
    r = row(conn, "SELECT * FROM threads WHERE id=?", thread_id)
    if not r or not can_see(user, r["owner_id"]):
        return None
    return dict(r)


def latest(conn, user: User, space_id: str | None = None) -> dict | None:
    w, a = visible(user)
    sql = f"SELECT * FROM threads WHERE archived=0 AND {w}"
    if space_id:
        sql += " AND space_id = ?"
        a = [*a, space_id]
    r = row(conn, sql + " ORDER BY updated_at DESC LIMIT 1", *a)
    return dict(r) if r else None


def listing(conn, user: User, q: str = "", space_id: str | None = None, limit: int = 20,
            archived: bool = False) -> list[dict]:
    w, a = visible(user)
    sql = f"SELECT t.*, (SELECT COUNT(*) FROM chat c WHERE c.thread_id=t.id) AS messages FROM threads t WHERE {w}"
    sql += " AND archived=?" if not archived else " AND archived IN (0, ?)"
    a = [*a, 1 if archived else 0]
    if space_id:
        sql += " AND space_id = ?"
        a.append(space_id)
    if q.strip():
        sql += (" AND (title LIKE ? OR EXISTS (SELECT 1 FROM chat c WHERE c.thread_id=t.id AND c.role='user'"
                " AND c.text LIKE ?))")
        like = f"%{q.strip()[:80]}%"
        a += [like, like]
    return [dict(r) for r in rows(conn, sql + " ORDER BY updated_at DESC LIMIT ?", *a, max(1, min(limit, 200)))]


def update(conn, user: User, thread_id: str, *, title: str | None = None, archived: bool | None = None,
           space_id: str | None = None) -> dict | None:
    t = get(conn, user, thread_id)
    if not t:
        return None
    if title is not None:
        title = title.strip()
        if not title or len(title) > 80:
            raise ValueError("a chat title is 1-80 characters")
        conn.execute("UPDATE threads SET title=? WHERE id=?", (title, thread_id))
    if archived is not None:
        conn.execute("UPDATE threads SET archived=? WHERE id=?", (int(archived), thread_id))
    if space_id is not None:
        conn.execute("UPDATE threads SET space_id=? WHERE id=?", (space_id or None, thread_id))
    audit.log(conn, f"human:{user.name if user.id else 'ui'}", "thread_updated",
              {"thread": thread_id, "title": title is not None, "archived": archived})
    return get(conn, user, thread_id)


def touch(conn, thread_id: str) -> None:
    conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (now(), thread_id))


def for_space(conn, owner_id: str | None, space_id: str, title: str) -> str:
    """The thread an agent's report or a desk summary lands in: the space's newest chat, or a new one."""
    with tx(conn):  # a desk summary and an agent report finishing together get one chat, not two
        r = row(conn, "SELECT id FROM threads WHERE owner_id IS ? AND space_id=? AND archived=0"
                      " ORDER BY updated_at DESC LIMIT 1", owner_id, space_id)
        if r:
            return r["id"]
        return create(conn, User(owner_id, "", True), title, space_id)
