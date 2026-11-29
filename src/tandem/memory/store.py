"""Memory with provenance. Trust flags only ever ratchet one way: untrusted and private stick.

Untrusted memories (anything derived from files, web, email, webhooks, or a run that read them) are
returned only as <data> blocks, can never become procedural, and nothing reads memory to grant permissions.
"""
from __future__ import annotations

import json
import re

from .. import audit
from ..agent.prompts import data_block
from ..db import new_id, now, tx

UNTRUSTED_SOURCES = {"file", "web", "email", "webhook", "tool", "connector"}
ANY = object()  # space filter meaning "every space" (the human's own views); None = shared memories only


def _space_sql(space_id) -> tuple[str, list]:
    """Agents see shared memories plus their own space's; never another space's."""
    if space_id is ANY:
        return "", []
    if space_id is None:
        return " AND space_id IS NULL", []
    return " AND (space_id IS NULL OR space_id = ?)", [space_id]
KINDS = {"episodic", "semantic", "procedural"}


def _owner_sql(owner, where: str, args: list) -> tuple[str, list]:
    """owner: an auth.User (whose memories to show) or None for no owner filter (single-user installs)."""
    if owner is None:
        return where, args
    from ..auth import visible
    sql, more = visible(owner)
    return f"{where} AND {sql}", [*args, *more]


class Memory:
    def __init__(self, conn, gw=None):
        self.conn, self.gw = conn, gw

    async def _embed(self, text: str) -> list[float] | None:
        if not (self.gw and self.conn.has_vec):
            return None
        vecs = await self.gw.embed([text])
        return vecs[0] if vecs else None

    async def add(self, kind: str, content: str, source_type: str, source_ref: str, *, untrusted: bool,
                  private: bool = False, derived_from: list[str] = (), actor: str = "daemon",
                  space_id: str | None = None, owner_id: str | None = None) -> str:
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind {kind}")
        if not source_ref:
            raise ValueError("every memory needs provenance (source_ref)")
        untrusted = untrusted or source_type in UNTRUSTED_SOURCES
        if kind == "procedural" and (untrusted or source_type != "user"):
            raise PermissionError("only a human can teach a procedure; untrusted content never becomes one")
        mid = new_id()
        emb = await self._embed(content)
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO memories (id,kind,content,source_type,source_ref,derived_from,untrusted,private,"
                "space_id,owner_id,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (mid, kind, content, source_type, source_ref, json.dumps(list(derived_from)), int(untrusted),
                 int(private), space_id, owner_id, now()))
            if emb is not None:
                self._put_vec(mid, emb)
        audit.log(self.conn, actor, "memory_added", {"memory": mid, "kind": kind, "source": source_type,
                                                     "ref": source_ref, "untrusted": untrusted, "private": private,
                                                     "space": space_id})
        return mid

    def _put_vec(self, mid: str, emb: list[float]) -> None:
        import sqlite_vec
        rowid = self.conn.execute("SELECT rowid FROM memories WHERE id=?", (mid,)).fetchone()[0]
        try:
            self.conn.execute("INSERT INTO memories_vec(rowid, embedding) VALUES (?, ?)",
                              (rowid, sqlite_vec.serialize_float32(emb)))
        except Exception:  # dimension mismatch after an embed-model change: keyword search still works
            pass

    async def search(self, query: str, k: int = 5, *, include_private: bool = True, space_id=ANY,
                     owner=None) -> list[dict]:
        """Hybrid retrieval: FTS5 (bm25) + sqlite-vec KNN, fused with reciprocal rank fusion."""
        ranks: dict[int, float] = {}
        tokens = re.findall(r"\w+", query.lower())[:12]
        if tokens:
            fts = " OR ".join(f'"{t}"' for t in tokens)
            for i, r in enumerate(self.conn.execute(
                    "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? ORDER BY bm25(memories_fts) LIMIT 60", (fts,))):
                ranks[r[0]] = ranks.get(r[0], 0) + 1 / (60 + i)
        emb = await self._embed(query)
        if emb is not None:
            import sqlite_vec
            try:
                for i, r in enumerate(self.conn.execute(
                        "SELECT rowid, distance FROM memories_vec WHERE embedding MATCH ? AND k = 20 ORDER BY distance",
                        (sqlite_vec.serialize_float32(emb),))):
                    ranks[r[0]] = ranks.get(r[0], 0) + 1 / (60 + i)
            except Exception:
                pass
        if not ranks:
            return []
        q = ",".join("?" * len(ranks))
        where, args = _space_sql(space_id)
        where, args = _owner_sql(owner, where, args)
        found = {r["rowid"]: dict(r) for r in self.conn.execute(
            f"SELECT rowid, * FROM memories WHERE rowid IN ({q}) AND superseded_by IS NULL AND strength >= 0.05{where}",
            [*ranks, *args])}
        out = [found[rid] for rid in sorted(ranks, key=ranks.get, reverse=True) if rid in found]
        if not include_private:
            out = [m for m in out if not m["private"]]
        out = out[:k]
        for m in out:
            self.conn.execute("UPDATE memories SET strength=MIN(1.0, strength+0.1), last_used_at=? WHERE id=?",
                              (now(), m["id"]))
        return out

    def procedures(self, include_private: bool = True, space_id=ANY, owner=None) -> list[str]:
        where, args = _owner_sql(owner, *_space_sql(space_id))
        rows = self.conn.execute("SELECT content, private FROM memories WHERE kind='procedural' AND untrusted=0"
                                 f" AND superseded_by IS NULL{where} ORDER BY created_at", args).fetchall()
        return [r["content"] for r in rows if include_private or not r["private"]]


def render(memories: list[dict]) -> str:
    """For a model: provenance on every item; untrusted items fenced as data."""
    parts = []
    for m in memories:
        head = f"[{m['kind']} memory {m['id'][-8:]} from {m['source_type']}:{m['source_ref'][:80]}]"
        if m["untrusted"]:
            parts.append(data_block(f"memory:{m['id'][-8:]}", f"{head}\n{m['content']}"))
        else:
            parts.append(f"{head}\n{m['content']}")
    return "\n\n".join(parts) or "no matching memories"
