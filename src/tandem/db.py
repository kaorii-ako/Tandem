"""SQLite access. One autocommit connection; `tx()` for atomic multi-statement writes."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import Problem, home

from . import resources

SCHEMA = resources.path("schema.sql").read_text()
VERSION = 10

# Additive migrations, applied in order to databases created at an older version.
MIGRATIONS = {
    2: [
        """CREATE TABLE chat (
             id         INTEGER PRIMARY KEY,
             role       TEXT NOT NULL CHECK (role IN ('user','agent','note')),
             text       TEXT NOT NULL,
             task_id    TEXT REFERENCES tasks(id),
             created_at TEXT NOT NULL)""",
        "CREATE INDEX chat_task ON chat(task_id)",
    ],
    3: [  # small durable state: notifier cursors, watchdog marks
        "CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
    ],
    4: [  # stocks: delayed daily bars, watchlist, price alerts, and a paper-trading account (no real money)
        """CREATE TABLE stock_bars (
             symbol TEXT NOT NULL, day TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
             close REAL NOT NULL, volume REAL NOT NULL, PRIMARY KEY (symbol, day))""",
        """CREATE TABLE stock_watchlist (
             symbol TEXT PRIMARY KEY, note TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL)""",
        """CREATE TABLE stock_alerts (
             id TEXT PRIMARY KEY, symbol TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN ('above','below')),
             price REAL NOT NULL, status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','fired','deleted')),
             created_at TEXT NOT NULL, fired_at TEXT, fired_price REAL)""",
        """CREATE TABLE paper_account (
             id INTEGER PRIMARY KEY CHECK (id = 1), cash REAL NOT NULL, start_equity REAL NOT NULL,
             created_at TEXT NOT NULL)""",
        """CREATE TABLE paper_positions (
             symbol TEXT PRIMARY KEY, qty INTEGER NOT NULL CHECK (qty > 0), entry REAL NOT NULL, stop REAL NOT NULL,
             initial_stop REAL NOT NULL, setup TEXT NOT NULL, partial_taken INTEGER NOT NULL DEFAULT 0,
             opened_at TEXT NOT NULL, opened_day TEXT NOT NULL)""",
        """CREATE TABLE paper_trades (
             id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL CHECK (side IN ('buy','sell')),
             qty INTEGER NOT NULL, price REAL NOT NULL, reason TEXT NOT NULL, day TEXT NOT NULL,
             r_multiple REAL, pnl REAL, created_at TEXT NOT NULL)""",
    ],
    5: [  # spaces (School, Dev, Life, Stocks...) with their own agents, memory, accounts and alert rules
        """CREATE TABLE spaces (
             id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', scope_dir TEXT,
             alert_events TEXT NOT NULL DEFAULT '[]', accounts TEXT NOT NULL DEFAULT '[]',
             archived INTEGER NOT NULL DEFAULT 0, owner_id TEXT, created_at TEXT NOT NULL,
             UNIQUE (owner_id, name))""",
        """CREATE TABLE agents (
             id TEXT PRIMARY KEY, space_id TEXT NOT NULL REFERENCES spaces(id), name TEXT NOT NULL,
             instructions TEXT NOT NULL, tools TEXT NOT NULL DEFAULT '[]', schedule TEXT NOT NULL DEFAULT '',
             template TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
             pin_local INTEGER NOT NULL DEFAULT 0, notify INTEGER NOT NULL DEFAULT 1, last_run_at TEXT,
             created_at TEXT NOT NULL, UNIQUE (space_id, name))""",
        "ALTER TABLE tasks ADD COLUMN space_id TEXT",
        "ALTER TABLE tasks ADD COLUMN agent_id TEXT",
        "ALTER TABLE tasks ADD COLUMN tools TEXT",  # JSON allowlist of tool names; NULL = no extra limit
        "CREATE INDEX tasks_space ON tasks(space_id, created_at)",
        "ALTER TABLE memories ADD COLUMN space_id TEXT",  # NULL = shared by every space
    ],
    6: [  # accounts for public mode; owner_id NULL = the local user / system (single-user installs)
        """CREATE TABLE users (
             id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, pw_hash TEXT NOT NULL,
             is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)""",
        """CREATE TABLE sessions (
             token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), csrf TEXT NOT NULL,
             created_at TEXT NOT NULL, expires_at TEXT NOT NULL)""",
        "ALTER TABLE tasks ADD COLUMN owner_id TEXT",
        "CREATE INDEX tasks_owner ON tasks(owner_id, created_at)",
        "ALTER TABLE chat ADD COLUMN owner_id TEXT",
        "ALTER TABLE memories ADD COLUMN owner_id TEXT",
    ],
    7: [  # public mode: each person's own model account (encrypted key) and optional two-factor sign-in
        """CREATE TABLE user_models (
             user_id TEXT PRIMARY KEY REFERENCES users(id),
             provider TEXT NOT NULL CHECK (provider IN ('anthropic','openai')),
             model TEXT NOT NULL, base_url TEXT NOT NULL DEFAULT '', key_enc TEXT NOT NULL,
             in_per_mtok REAL NOT NULL, out_per_mtok REAL NOT NULL, daily_usd REAL NOT NULL,
             key_hint TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)""",
        "ALTER TABLE users ADD COLUMN totp_enc TEXT",
        "ALTER TABLE users ADD COLUMN totp_on INTEGER NOT NULL DEFAULT 0",
    ],
    8: [  # paper shorts (very extended stocks that lose the 10 EMA), off unless stocks.allow_shorts
        "ALTER TABLE paper_positions ADD COLUMN side TEXT NOT NULL DEFAULT 'long' CHECK (side IN ('long','short'))",
    ],
    9: [  # chat-first app: several chats (threads), space kinds and tints, "done when" criteria, playbooks
        """CREATE TABLE threads (
             id TEXT PRIMARY KEY, owner_id TEXT, title TEXT NOT NULL, space_id TEXT,
             created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0)""",
        "CREATE INDEX threads_owner ON threads(owner_id, updated_at)",
        "ALTER TABLE chat ADD COLUMN thread_id TEXT",
        "ALTER TABLE chat ADD COLUMN kind TEXT",  # NULL = a plain message; e.g. stocks_summary for a desk card
        "ALTER TABLE chat ADD COLUMN data TEXT",  # JSON numbers for a card (written by code, never by a model)
        "CREATE INDEX chat_thread ON chat(thread_id, id)",
        # every existing message goes into one thread per owner, titled "Earlier"
        """INSERT INTO threads (id, owner_id, title, space_id, created_at, updated_at)
             SELECT lower(hex(randomblob(12))), owner_id, 'Earlier', NULL, MIN(created_at), MAX(created_at)
             FROM chat GROUP BY owner_id""",
        "UPDATE chat SET thread_id = (SELECT t.id FROM threads t WHERE t.owner_id IS chat.owner_id AND t.title='Earlier')",
        "ALTER TABLE spaces ADD COLUMN kind TEXT DEFAULT 'general'",  # life | dev | stocks | general
        "ALTER TABLE spaces ADD COLUMN tint TEXT",  # one of the preset hue names, or NULL for the default accent
        "UPDATE spaces SET kind='life' WHERE lower(name) IN ('life','school')",
        "UPDATE spaces SET kind='dev' WHERE lower(name) IN ('dev','code','work')",
        "UPDATE spaces SET kind='stocks' WHERE lower(name) IN ('stocks','trading','markets')",
        "ALTER TABLE tasks ADD COLUMN criteria TEXT",  # JSON list of "done when" lines and their results
        """CREATE TABLE playbooks (
             id TEXT PRIMARY KEY, owner_id TEXT, space_id TEXT, name TEXT NOT NULL, text TEXT NOT NULL,
             scope_dir TEXT, criteria TEXT NOT NULL DEFAULT '[]', enabled INTEGER NOT NULL DEFAULT 1,
             example INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
        "CREATE INDEX playbooks_owner ON playbooks(owner_id, name)",
    ],
    10: [  # subscription CLI calls are capped by invocation count, not estimated dollars
        """CREATE TABLE claude_code_runs (
             run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, started_at TEXT NOT NULL)""",
        "CREATE INDEX claude_code_runs_task ON claude_code_runs(task_id, started_at)",
        "CREATE INDEX claude_code_runs_day ON claude_code_runs(started_at)",
    ],
}


class Conn(sqlite3.Connection):
    """One connection serves the web thread pool and the daemon's event loop. Every statement, and every
    transaction from BEGIN to COMMIT, holds one re-entrant lock, so threads never land inside each other's
    transaction and lastrowid always belongs to the statement that set it. Statements are short; nothing
    awaits while holding the lock (tx() is a plain `with`)."""
    has_vec = False

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.lock = threading.RLock()

    def execute(self, *a, **k):
        return self._retry(super().execute, a, k)

    def executemany(self, *a, **k):
        return self._retry(super().executemany, a, k)

    def _retry(self, fn, a, k):
        """Run one statement under the lock. SQLite's own busy wait is short (BUSY_MS); when another process holds
        the write lock, wait here with the lock released, so other threads (the event loop) keep going."""
        deadline = time.monotonic() + BUSY_WAIT_S
        while True:
            with self.lock:
                try:
                    return fn(*a, **k)
                except sqlite3.OperationalError as e:
                    # inside our own transaction there is nothing to wait for: the lock is already ours
                    if not _busy(e) or self.in_transaction or time.monotonic() > deadline:
                        raise
            time.sleep(0.02)


BUSY_MS = 50  # SQLite waits this long for another process's write lock while holding ours...
BUSY_WAIT_S = 10.0  # ...then we retry with ours released, up to this long in all


def _busy(e: Exception) -> bool:
    m = str(e).lower()
    return "locked" in m or "busy" in m


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    """Time-sortable id: 12 hex chars of ms timestamp + 12 random hex chars."""
    return f"{int(time.time() * 1000):012x}{secrets.token_hex(6)}"


def connect(path: Path | str | None = None, embed_dim: int = 768) -> Conn:
    path = Path(path) if path else home() / "tandem.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    # One connection serves the web thread pool and the daemon. sqlite3's statement cache would hand the same
    # prepared statement to two threads running the same SQL ("bad parameter or other API misuse"), so it is off.
    conn = sqlite3.connect(path, timeout=BUSY_MS / 1000, isolation_level=None,
                           check_same_thread=False, factory=Conn, cached_statements=0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError as e:
        conn.close()
        raise Problem(f"Tandem's database {path} can't be opened ({e}). Move it somewhere else to start with an "
                      "empty one, or restore a backup of it.") from None
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.has_vec = True
    except Exception:  # degrade to FTS-only retrieval
        conn.has_vec = False
    with tx(conn):
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise Problem(f"Tandem's database {path} was last used by a newer version of Tandem (format {version}; "
                          f"this one reads up to {VERSION}). Update Tandem, or restore the backup taken before it "
                          "updated.")
        if version == 0:
            _init(conn)
            version = 1
        for v in range(version + 1, VERSION + 1):
            for stmt in MIGRATIONS[v]:
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version={v}")
    if conn.has_vec:
        conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS memories_vec USING vec0(embedding float[{int(embed_dim)}])")
    return conn


def _init(conn: Conn) -> None:
    # executescript() would COMMIT our tx; run statements one by one instead.
    for stmt in _split(SCHEMA):
        conn.execute(stmt)
    conn.execute("PRAGMA user_version=1")


def _split(script: str) -> list[str]:
    """Split on ';' at statement boundaries (triggers contain inner ';')."""
    out, buf = [], ""
    for line in script.splitlines():
        if line.strip().startswith("--"):
            continue
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    return [s for s in out if s.strip(" ;\n")]


@contextmanager
def tx(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE ... COMMIT. Re-entrant: nested use (same thread) joins the outer transaction. The
    connection's lock is held from BEGIN to COMMIT, so another thread waits instead of joining or ending this
    one; while another *process* holds the write lock, the wait happens with our lock released, so the event
    loop and other threads keep running."""
    lock = getattr(conn, "lock", None)
    if lock is None:  # a plain sqlite3 connection (tools)
        if conn.in_transaction:
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            _end(conn, "ROLLBACK")
            raise
        _commit(conn)
        return
    deadline = time.monotonic() + BUSY_WAIT_S
    while True:
        lock.acquire()
        if conn.in_transaction:  # nested, same thread: join the outer transaction
            try:
                yield conn
            finally:
                lock.release()
            return
        try:
            sqlite3.Connection.execute(conn, "BEGIN IMMEDIATE")
            break
        except sqlite3.OperationalError as e:
            lock.release()
            if not _busy(e) or time.monotonic() > deadline:
                raise
            time.sleep(0.02)
    try:
        yield conn
    except BaseException:
        _end(conn, "ROLLBACK")
        raise
    else:
        _commit(conn)
    finally:
        lock.release()


def _end(conn, sql: str) -> None:
    """ROLLBACK only if a transaction is still open: SQLite ends it by itself after a full disk or an I/O
    error, and a second ROLLBACK would hide the real error."""
    if conn.in_transaction:
        sqlite3.Connection.execute(conn, sql)


def _commit(conn) -> None:
    """A COMMIT that fails (a deferred foreign key, a full disk) must not leave the shared connection inside the
    transaction: every later write would silently join it and never commit."""
    try:
        sqlite3.Connection.execute(conn, "COMMIT")
    except BaseException:
        _end(conn, "ROLLBACK")
        raise


def row(conn, sql: str, *args) -> sqlite3.Row | None:
    return conn.execute(sql, args).fetchone()


def rows(conn, sql: str, *args) -> list[sqlite3.Row]:
    return conn.execute(sql, args).fetchall()


def kv_get(conn, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def kv_set(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO kv (key, value, updated_at) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET"
                 " value=excluded.value, updated_at=excluded.updated_at", (key, value, now()))


def dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, default=str)
