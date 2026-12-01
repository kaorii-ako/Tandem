"""Encryption at rest for secrets people paste into the app (their model API keys, two-factor seeds).

Fernet (AES-128-CBC + HMAC-SHA256) with a random machine key in ~/.tandem/vault.key, mode 0600. Someone
who can read both the database and that file can decrypt; the point is that a copied database, a backup
or a log never carries usable keys.
"""
from __future__ import annotations

import json
import os
import re

from cryptography.fernet import Fernet, InvalidToken

from .config import home


def _key() -> bytes:
    p = home() / "vault.key"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return p.read_bytes().strip()


def seal(plain: str) -> str:
    return Fernet(_key()).encrypt(plain.encode()).decode()


def unseal(token: str) -> str:
    try:
        return Fernet(_key()).decrypt(token.encode()).decode()
    except InvalidToken:
        raise ValueError("this secret can't be decrypted (vault.key changed); enter it again") from None


# ---------- secrets for env-var names in the config (bot tokens, API keys) ----------
# The config names env vars; values can come from the real environment or from this encrypted store, which
# `tandem up` loads at start. That way a daemon started at login or from the app menu still has them.

NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
HINTS = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "PRIVATE_KEY", "CREDENTIAL", "_KEY")
PREFIXES = ("ANTHROPIC_", "OPENAI_", "GEMINI_", "GOOGLE_", "AWS_", "AZURE_", "OPENROUTER_", "GROQ_", "XAI_",
            "TANDEM_", "COMPOSIO_", "LINEAR_", "NOTION_", "GITHUB_", "GH_", "DISCORD_", "TELEGRAM_", "NTFY_")


def _store():
    return home() / "secrets.json"


def _read() -> dict:
    p = _store()
    return json.loads(p.read_text()) if p.exists() else {}


def _write(data: dict) -> None:
    p = _store()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def set_secret(name: str, value: str) -> None:
    if not NAME.match(name or ""):
        raise ValueError("secret names look like TANDEM_TELEGRAM_BOT_TOKEN (capitals, digits, underscores)")
    value = (value or "").strip()
    if not value:
        raise ValueError("empty secret")
    data = _read()
    data[name] = seal(value)
    _write(data)
    os.environ[name] = value  # usable right away, no restart


def delete_secret(name: str) -> None:
    data = _read()
    if data.pop(name, None) is not None:
        _write(data)
        os.environ.pop(name, None)


def stored_names() -> list[str]:
    return sorted(_read())


def load_into_env(exclude: set[str] | None = None) -> list[str]:
    """Stored secrets become env vars for this process; a real env var of the same name wins."""
    loaded = []
    for name, tok in _read().items():
        if name in (exclude or set()):
            continue
        if name not in os.environ:
            try:
                os.environ[name] = unseal(tok)
                loaded.append(name)
            except ValueError:
                continue
    return loaded


def scrubbed_env() -> dict:
    """The environment for commands Tandem runs on the host (verify, approved shell, harnesses): no tokens."""
    stored = set(_read())
    return {k: v for k, v in os.environ.items()
            if k not in stored and not k.startswith(PREFIXES) and not any(h in k.upper() for h in HINTS)}
