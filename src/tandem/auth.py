"""Accounts for public (multi-user) mode: scrypt password hashes, server-side sessions, a login limiter.

Single-user installs never touch this: with public mode off, the API is localhost-only and guarded by
the per-install token, and everything belongs to the local user (owner_id NULL).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import audit
from .db import new_id, now, row, rows

N, R, P = 2**14, 8, 1  # scrypt cost: ~16 MB and tens of ms per guess
USERNAME = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
MIN_PASSWORD = 10


@dataclass(frozen=True)
class User:
    id: str | None  # None = the local single user
    name: str
    admin: bool


LOCAL = User(None, "you", True)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=N, r=R, p=P, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${N}${R}${P}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, dk = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=len(dk) // 2)
        return hmac.compare_digest(got.hex(), dk)
    except (ValueError, TypeError):
        return False


_DUMMY = None


def _dummy_hash() -> str:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password(secrets.token_hex(8))
    return _DUMMY


def check_new(username: str, password: str) -> None:
    if not USERNAME.match(username or ""):
        raise ValueError("usernames are 3-32 letters, digits, dots, dashes or underscores")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"passwords need at least {MIN_PASSWORD} characters")


def create_user(conn, username: str, password: str, *, admin: bool = False, actor: str = "human:cli") -> str:
    check_new(username, password)
    if row(conn, "SELECT 1 FROM users WHERE username=?", username):
        raise ValueError(f"there is already a user called {username}")
    uid = new_id()
    conn.execute("INSERT INTO users (id, username, pw_hash, is_admin, created_at) VALUES (?,?,?,?,?)",
                 (uid, username, hash_password(password), int(admin), now()))
    audit.log(conn, actor, "user_created", {"user": uid, "username": username, "admin": admin})
    return uid


def set_password(conn, username: str, password: str, actor: str) -> None:
    check_new(username, password)
    u = row(conn, "SELECT id FROM users WHERE username=?", username)
    if not u:
        raise ValueError(f"no user {username}")
    conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), u["id"]))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))  # sign out everywhere
    audit.log(conn, actor, "password_changed", {"user": u["id"]})


def disable_user(conn, username: str, actor: str) -> None:
    u = row(conn, "SELECT id FROM users WHERE username=?", username)
    if not u:
        raise ValueError(f"no user {username}")
    conn.execute("UPDATE users SET disabled=1 WHERE id=?", (u["id"],))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    audit.log(conn, actor, "user_disabled", {"user": u["id"]})


def list_users(conn) -> list[dict]:
    return [dict(r) for r in rows(conn, "SELECT id, username, is_admin, disabled, created_at FROM users ORDER BY created_at")]


def any_admin(conn) -> bool:
    return bool(row(conn, "SELECT 1 FROM users WHERE is_admin=1 AND disabled=0"))


def authenticate(conn, username: str, password: str) -> User | None:
    u = row(conn, "SELECT * FROM users WHERE username=?", username or "")
    if not u:
        verify_password(password or "", _dummy_hash())  # same work either way: no username probing by timing
        return None
    if not verify_password(password or "", u["pw_hash"]) or u["disabled"]:
        return None
    return User(u["id"], u["username"], bool(u["is_admin"]))


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user: User, days: float) -> tuple[str, str]:
    """Returns (session token for the cookie, CSRF token for the page). Only hashes are stored."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    exp = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="milliseconds")
    conn.execute("INSERT INTO sessions (token_hash, user_id, csrf, created_at, expires_at) VALUES (?,?,?,?,?)",
                 (_h(token), user.id, csrf, now(), exp))
    audit.log(conn, f"human:{user.name}", "signed_in", {"user": user.id})
    return token, csrf


def session(conn, token: str | None) -> tuple[User, str] | None:
    """(user, csrf) for a live session cookie, else None."""
    if not token:
        return None
    r = row(conn, "SELECT s.csrf, s.expires_at, u.id, u.username, u.is_admin, u.disabled FROM sessions s"
                  " JOIN users u ON s.user_id=u.id WHERE s.token_hash=?", _h(token))
    if not r or r["disabled"] or r["expires_at"] < now():
        return None
    return User(r["id"], r["username"], bool(r["is_admin"])), r["csrf"]


def end_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))


class Limiter:
    """At most `n` failed logins per key in `window_s`; in memory, so a restart resets it."""

    def __init__(self, n: int = 5, window_s: float = 900):
        self.n, self.window_s, self.fails = n, window_s, {}

    def blocked(self, key: str) -> bool:
        t = time.monotonic()
        self.fails[key] = [x for x in self.fails.get(key, []) if t - x < self.window_s]
        return len(self.fails[key]) >= self.n

    def fail(self, key: str) -> None:
        self.fails.setdefault(key, []).append(time.monotonic())

    def ok(self, key: str) -> None:
        self.fails.pop(key, None)


def visible(user: User | None, col: str = "owner_id") -> tuple[str, list]:
    """SQL for what a user may see. Local user: system rows (all of them, on a single-user install).
    Admin: system rows and their own. Anyone else: only their own."""
    if user is None or user.id is None:
        return f"{col} IS NULL", []
    if user.admin:
        return f"({col} IS NULL OR {col} = ?)", [user.id]
    return f"{col} = ?", [user.id]


def owner_of(task: dict) -> User:
    return User(task.get("owner_id"), "", bool(task.get("owner_admin", True)))


def can_see(user: User, owner_id: str | None) -> bool:
    if user.id is None:
        return owner_id is None
    return owner_id == user.id or (user.admin and owner_id is None)


# ---------- two-factor sign-in (TOTP, RFC 6238: any authenticator app) ----------

_used_codes: dict[str, int] = {}  # user id -> last accepted time step (no code works twice)


def totp(secret_b32: str, step: int) -> str:
    import base64
    import struct
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), "sha1").digest()
    o = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_check(user_id: str, secret_b32: str, code: str, at: float | None = None) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()):
        return False
    step = int((at or time.time()) // 30)
    for s in (step - 1, step, step + 1):  # a 30-second clock drift either way
        if hmac.compare_digest(totp(secret_b32, s), code) and _used_codes.get(user_id, -1) < s:
            _used_codes[user_id] = s
            return True
    return False


def totp_begin(conn, user: User) -> dict:
    """A new secret, stored sealed but not active until confirmed with a code."""
    import base64

    from . import vault
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    conn.execute("UPDATE users SET totp_enc=?, totp_on=0 WHERE id=?", (vault.seal(secret), user.id))
    uri = f"otpauth://totp/Tandem:{user.name}?secret={secret}&issuer=Tandem&digits=6&period=30"
    return {"secret": secret, "uri": uri}


def _secret(conn, user_id: str) -> str | None:
    from . import vault
    r = row(conn, "SELECT totp_enc FROM users WHERE id=?", user_id)
    return vault.unseal(r["totp_enc"]) if r and r["totp_enc"] else None


def totp_confirm(conn, user: User, code: str) -> bool:
    s = _secret(conn, user.id)
    if not s or not totp_check(user.id, s, code):
        return False
    conn.execute("UPDATE users SET totp_on=1 WHERE id=?", (user.id,))
    audit.log(conn, f"human:{user.name}", "two_factor_on", {"user": user.id})
    return True


def totp_off(conn, user_id: str, actor: str) -> None:
    conn.execute("UPDATE users SET totp_on=0, totp_enc=NULL WHERE id=?", (user_id,))
    audit.log(conn, actor, "two_factor_off", {"user": user_id})


def totp_required(conn, user_id: str) -> bool:
    r = row(conn, "SELECT totp_on FROM users WHERE id=?", user_id)
    return bool(r and r["totp_on"])


def totp_verify(conn, user_id: str, code: str) -> bool:
    s = _secret(conn, user_id)
    return bool(s and totp_check(user_id, s, code))


def change_password(conn, user: User, old: str, new: str) -> None:
    r = row(conn, "SELECT username, pw_hash FROM users WHERE id=?", user.id)
    if not r or not verify_password(old or "", r["pw_hash"]):
        raise PermissionError("your current password is wrong")
    set_password(conn, r["username"], new, f"human:{user.name}")


def enable_user(conn, username: str, actor: str) -> None:
    u = row(conn, "SELECT id FROM users WHERE username=?", username)
    if not u:
        raise ValueError(f"no user {username}")
    conn.execute("UPDATE users SET disabled=0 WHERE id=?", (u["id"],))
    audit.log(conn, actor, "user_enabled", {"user": u["id"]})
