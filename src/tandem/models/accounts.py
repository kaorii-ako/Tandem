"""Each person's own model account in public mode: Claude (Anthropic API key) or any OpenAI-compatible API
(OpenAI and its Codex models, OpenRouter, Groq...). Their tasks escalate to it, never to the admin's, and
spend against their own daily cap. Keys are encrypted at rest (vault.py) and never sent back to the browser.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import SimpleNamespace
from urllib.parse import urlparse

from .. import audit, vault
from ..db import now, row
from .cost import _day_start_utc

MODEL = re.compile(r"^[\w.\-:/@]{1,128}$")


def public_https(url: str) -> None:
    """Someone else's API address must be a public HTTPS host: never this machine or its network (SSRF)."""
    import ipaddress
    import socket
    u = urlparse(url or "")
    if u.scheme != "https" or not u.hostname:
        raise ValueError("the API address must start with https:// (e.g. https://api.openai.com/v1)")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or 443)
    except OSError:
        raise ValueError(f"can't find {u.hostname}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError(f"{u.hostname} is not a public address")


@dataclass
class Account:
    user_id: str
    provider: str  # anthropic | openai
    model: str
    base_url: str
    in_per_mtok: float
    out_per_mtok: float
    daily_usd: float
    key_hint: str

    def view(self) -> dict:
        return {"provider": self.provider, "model": self.model, "base_url": self.base_url,
                "in_per_mtok": self.in_per_mtok, "out_per_mtok": self.out_per_mtok, "daily_usd": self.daily_usd,
                "key_hint": self.key_hint}


def get(conn, user_id: str | None) -> Account | None:
    if not user_id:
        return None
    r = row(conn, "SELECT * FROM user_models WHERE user_id=?", user_id)
    if not r:
        return None
    return Account(r["user_id"], r["provider"], r["model"], r["base_url"], r["in_per_mtok"], r["out_per_mtok"],
                   r["daily_usd"], r["key_hint"])


def save(conn, user_id: str, *, provider: str, model: str, api_key: str = "", base_url: str = "",
         in_per_mtok: float, out_per_mtok: float, daily_usd: float, actor: str) -> Account:
    """api_key empty keeps the saved key (so changing the model doesn't mean pasting the key again)."""
    if provider not in ("anthropic", "openai"):
        raise ValueError("provider must be anthropic or openai")
    if not MODEL.match(model or ""):
        raise ValueError("enter a model name, e.g. claude-sonnet-5-5 or gpt-5.1-codex")
    if provider == "openai":
        public_https(base_url)
    else:
        base_url = ""
    if not (0 < in_per_mtok <= 1000 and 0 < out_per_mtok <= 1000):
        raise ValueError("enter the model's prices (USD per million tokens) so your daily cap can be enforced")
    if not 0 < daily_usd <= 1000:
        raise ValueError("the daily cap must be between $0 and $1000")
    old = row(conn, "SELECT key_enc, key_hint FROM user_models WHERE user_id=?", user_id)
    key = (api_key or "").strip()
    if not key and not old:
        raise ValueError("paste your API key")
    if key and (len(key) < 16 or any(c.isspace() for c in key)):
        raise ValueError("that doesn't look like an API key")
    key_enc = vault.seal(key) if key else old["key_enc"]
    hint = f"…{key[-4:]}" if key else old["key_hint"]
    conn.execute("INSERT INTO user_models (user_id, provider, model, base_url, key_enc, in_per_mtok, out_per_mtok,"
                 " daily_usd, key_hint, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
                 " provider=excluded.provider, model=excluded.model, base_url=excluded.base_url,"
                 " key_enc=excluded.key_enc, in_per_mtok=excluded.in_per_mtok, out_per_mtok=excluded.out_per_mtok,"
                 " daily_usd=excluded.daily_usd, key_hint=excluded.key_hint, updated_at=excluded.updated_at",
                 (user_id, provider, model, base_url, key_enc, in_per_mtok, out_per_mtok, daily_usd, hint, now()))
    audit.log(conn, actor, "model_account_saved", {"user": user_id, "provider": provider, "model": model,
                                                   "base_url": base_url, "new_key": bool(key)})
    return get(conn, user_id)


def remove(conn, user_id: str, actor: str) -> None:
    conn.execute("DELETE FROM user_models WHERE user_id=?", (user_id,))
    audit.log(conn, actor, "model_account_removed", {"user": user_id})


def api_key(conn, user_id: str) -> str:
    return vault.unseal(row(conn, "SELECT key_enc FROM user_models WHERE user_id=?", user_id)["key_enc"])


def spent_today(conn, user_id: str) -> float:
    return conn.execute("SELECT COALESCE(SUM(m.cost_usd),0) FROM messages m JOIN runs r ON m.run_id=r.id"
                        " JOIN tasks t ON r.task_id=t.id WHERE t.owner_id=? AND m.created_at >= ?",
                        (user_id, _day_start_utc())).fetchone()[0]


def cost(acc: Account, tin: int, tout: int, cache_write: int = 0, cache_read: int = 0) -> float:
    return (tin * acc.in_per_mtok + cache_write * acc.in_per_mtok * 1.25 + cache_read * acc.in_per_mtok * 0.1
            + tout * acc.out_per_mtok) / 1e6


def client(conn, acc: Account, cfg):
    """A client for this account, shaped like the ones the gateway already uses."""
    key = api_key(conn, acc.user_id)
    if acc.provider == "anthropic":
        import anthropic

        from .claude import ClaudeClient
        c = ClaudeClient.__new__(ClaudeClient)
        c.cfg = SimpleNamespace(max_tokens=cfg.claude.max_tokens, effort=cfg.claude.effort, auth="api_key")
        c.client = anthropic.AsyncAnthropic(api_key=key, timeout=cfg.claude.timeout_s)
        return c
    import openai

    from .local import LocalClient
    public_https(acc.base_url)  # checked again at use: DNS can change after saving
    c = LocalClient.__new__(LocalClient)
    c.cfg = SimpleNamespace(max_tokens=cfg.claude.max_tokens, thinking=True, timeout_s=cfg.claude.timeout_s)
    c.client = openai.AsyncOpenAI(base_url=acc.base_url, api_key=key, timeout=cfg.claude.timeout_s, max_retries=1)
    return _Remote(c)


class _Remote:
    """A hosted OpenAI-compatible API: a bad key, rate limit or outage holds the task instead of failing it."""

    def __init__(self, inner):
        self.inner = inner

    async def complete(self, model, messages, tools=None, strict=False):
        import openai

        from .gateway import Unavailable
        try:
            return await self.inner.complete(model, messages, tools, strict=strict)
        except Unavailable as e:
            raise Unavailable(f"your model account is unreachable ({e})") from e
        except (openai.AuthenticationError, openai.PermissionDeniedError, openai.RateLimitError,
                openai.InternalServerError) as e:
            raise Unavailable(f"your model account refused the request ({e.__class__.__name__})") from e


async def verify(conn, acc: Account, cfg) -> dict:
    """List the provider's models (free): proves the key works and the model exists."""
    key = api_key(conn, acc.user_id)
    try:
        if acc.provider == "anthropic":
            import anthropic
            c = anthropic.AsyncAnthropic(api_key=key, timeout=30)
            names = [m.id async for m in c.models.list(limit=100)]
        else:
            import openai
            public_https(acc.base_url)
            c = openai.AsyncOpenAI(base_url=acc.base_url, api_key=key, timeout=30, max_retries=0)
            names = [m.id async for m in c.models.list()]
    except Exception as e:  # auth, network, wrong URL: say which
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    return {"ok": acc.model in names, "models": names[:20],
            "error": None if acc.model in names else f"{acc.model} is not in this account's model list"}
