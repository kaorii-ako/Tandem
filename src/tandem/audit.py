"""Append-only, hash-chained audit log. Every model call, tool call and decision lands here."""
from __future__ import annotations

import hashlib

from .db import dumps, now, tx

GENESIS = "0" * 64


def _hash(prev: str, ts: str, actor: str, event: str, task_id, run_id, data: str) -> str:
    return hashlib.sha256(f"{prev}|{ts}|{actor}|{event}|{task_id}|{run_id}|{data}".encode()).hexdigest()


def log(conn, actor: str, event: str, data: dict | None = None,
        task_id: str | None = None, run_id: str | None = None) -> int:
    payload = dumps(data or {})
    with tx(conn):  # IMMEDIATE lock: prev_hash read + insert are atomic across processes
        last = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        prev = last[0] if last else GENESIS
        ts = now()
        h = _hash(prev, ts, actor, event, task_id, run_id, payload)
        cur = conn.execute(
            "INSERT INTO audit_log (ts, actor, event, task_id, run_id, data, prev_hash, hash)"
            " VALUES (?,?,?,?,?,?,?,?)", (ts, actor, event, task_id, run_id, payload, prev, h))
        return cur.lastrowid


def verify(conn) -> tuple[bool, int | None]:
    """Recompute the chain. Returns (ok, first_bad_id)."""
    prev = GENESIS
    for r in conn.execute("SELECT * FROM audit_log ORDER BY id"):
        if r["prev_hash"] != prev or r["hash"] != _hash(prev, r["ts"], r["actor"], r["event"],
                                                         r["task_id"], r["run_id"], r["data"]):
            return False, r["id"]
        prev = r["hash"]
    return True, None


def tail(conn, n: int = 20):
    return conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (n,)).fetchall()[::-1]
