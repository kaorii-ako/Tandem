import pytest

from tandem import db


@pytest.fixture(autouse=True)
def tandem_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TANDEM_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("TANDEM_CONFIG", raising=False)
    for k in ("ANTHROPIC_API_KEY", "GITHUB_TOKEN", "LINEAR_API_KEY", "NOTION_TOKEN", "COMPOSIO_API_KEY"):
        monkeypatch.delenv(k, raising=False)  # tests never see this machine's real accounts
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)
    return tmp_path / "home"


@pytest.fixture
def conn(tandem_home):
    return db.connect(tandem_home / "t.db", embed_dim=4)


def exists_cmd(name: str) -> str:
    """A verify command that passes when `name` exists, on any OS (no POSIX `test`, `grep` or `sh`)."""
    import sys
    return f'"{sys.executable}" -c "import os,sys; sys.exit(0 if os.path.exists(\'{name}\') else 1)"'


def private_mode(path) -> bool:
    """File modes like 0600 are a POSIX feature; on Windows the per-user profile folder's ACL protects the data."""
    import os
    if os.name == "nt":
        return True
    return oct(path.stat().st_mode & 0o777) in ("0o600", "0o700")
