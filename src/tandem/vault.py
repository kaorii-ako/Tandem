"""Encryption at rest for secrets people paste into the app (their model API keys, two-factor seeds).

Fernet (AES-128-CBC + HMAC-SHA256) with a random machine key in ~/.tandem/vault.key, mode 0600. Someone
who can read both the database and that file can decrypt; the point is that a copied database, a backup
or a log never carries usable keys.
"""
from __future__ import annotations

import os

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
