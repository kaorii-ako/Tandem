"""Looking after your data: backups and restore, chat export, a problem report to attach to an issue, and a health check."""
from __future__ import annotations

import json
import platform
import re
import shutil
import sys
import sqlite3
import time
import zipfile
from contextlib import closing
from pathlib import Path

from .config import home

KEEP = ("tandem.yaml", "vault.key", "secrets.json")  # with tandem.db and connectors/: everything that isn't a cache
SECRET = re.compile(r"(?i)(key|token|secret|password|seed)")


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _db_copy(dest: Path) -> None:
    a, b = sqlite3.connect(home() / "tandem.db"), sqlite3.connect(dest)
    try:
        a.backup(b)  # consistent even while the service writes
    finally:
        a.close()
        b.close()


def backups() -> Path:
    p = home() / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def listing() -> list[dict]:
    return [{"name": p.name, "size": p.stat().st_size, "at": p.stat().st_mtime}
            for p in sorted(backups().glob("tandem-backup-*.zip"), reverse=True)]


def backup() -> Path:
    """Chats, spaces, memory, settings and saved secrets, without models and caches. The zip holds secrets: 0600."""
    out = backups() / f"tandem-backup-{_stamp()}.zip"
    tmp = backups() / f".{out.name}.db"
    try:
        if (home() / "tandem.db").exists():
            _db_copy(tmp)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            if tmp.exists():
                z.write(tmp, "tandem.db")
            for name in KEEP:
                if (home() / name).is_file():
                    z.write(home() / name, name)
            for f in sorted((home() / "connectors").glob("*")) if (home() / "connectors").is_dir() else []:
                if f.is_file():
                    z.write(f, f"connectors/{f.name}")
        out.chmod(0o600)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def _allowed(name: str) -> bool:
    return name in KEEP or name == "tandem.db" or bool(re.fullmatch(r"connectors/[\w.-]+", name))


def stage_restore(path: Path) -> list[str]:
    """Check a backup and unpack it for the next start. Nothing current changes until then."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ValueError(f"{path.name} isn't a Tandem backup ({e})") from None
    with z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if "tandem.db" not in names or not all(_allowed(n) for n in names):
            raise ValueError(f"{path.name} isn't a Tandem backup (it should hold tandem.db and settings only)")
        stage = home() / "restore"
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir()
        for n in names:
            (stage / n).parent.mkdir(parents=True, exist_ok=True)
            (stage / n).write_bytes(z.read(n))
    if not _sound(stage / "tandem.db"):
        shutil.rmtree(stage, ignore_errors=True)
        raise ValueError(f"the database in {path.name} is damaged; nothing was changed")
    return names


def _sound(db: Path) -> bool:
    try:
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as c:
            return c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


def finish_restore() -> Path | None:
    """At start, before the database opens: put a staged backup in place. What it replaces goes to before-restore-*."""
    stage = home() / "restore"
    if not (stage / "tandem.db").is_file():
        return None
    if not _sound(stage / "tandem.db"):
        shutil.rmtree(stage, ignore_errors=True)
        print("The staged backup's database is damaged, so it was not restored; your data is unchanged.", file=sys.stderr)
        return None
    old = home() / f"before-restore-{_stamp()}"
    old.mkdir()
    for n in ("tandem.db", "tandem.db-wal", "tandem.db-shm", *KEEP, "connectors"):
        if (home() / n).exists():
            shutil.move(home() / n, old / n)
    for f in stage.iterdir():
        shutil.move(f, home() / f.name)
    stage.rmdir()
    return old


def export_markdown(conn, thread: dict) -> str:
    out = [f"# {thread['title']}", ""]
    for r in conn.execute("SELECT c.role, c.text, c.created_at, t.result FROM chat c LEFT JOIN tasks t ON c.task_id=t.id"
                          " WHERE c.thread_id=? ORDER BY c.id", (thread["id"],)):
        who = {"user": "You", "agent": "Tandem"}.get(r["role"], "Note")
        text = r["text"] or r["result"] or ""
        out += [f"**{who}** · {r['created_at'][:16].replace('T', ' ')}", "", text, ""]
    return "\n".join(out)


def _strip(v):
    if isinstance(v, dict):
        return {k: ({n: "(removed)" for n in x} if k == "env" and isinstance(x, dict) else
                    "(removed)" if SECRET.search(k) and isinstance(x, str) and x and not k.endswith("_env") else _strip(x))
                for k, x in v.items()}
    if isinstance(v, list):
        return [_strip(x) for x in v]
    return _scrub(v) if isinstance(v, str) else v


def _tail(p: Path, n: int = 400) -> str:
    try:
        return "\n".join(p.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def _scrub(text: str) -> str:
    """Log lines can quote a token or a key; drop anything that looks like one."""
    text = re.sub(r"(?i)((?:token|key|secret|password|authorization)[\"'=:\s]+)[^\s\"',}]{8,}", r"\1(removed)", text)
    return re.sub(r"\b(sk-[\w-]{10,}|ghp_\w{20,}|[A-Za-z0-9_-]{40,})\b", "(removed)", text)


def report(health: list[dict], hardware: dict) -> Path:
    """A zip to attach to a GitHub issue: version, system, checks, recent logs, settings without secrets."""
    import yaml

    from .resources import version
    p = home() / "reports"
    p.mkdir(parents=True, exist_ok=True)
    out = p / f"tandem-report-{_stamp()}.zip"
    try:
        cfg = _strip(yaml.safe_load((home() / "tandem.yaml").read_text()) or {})
    except (OSError, yaml.YAMLError) as e:
        cfg = {"unreadable": str(e)}
    about = {"version": version(), "python": platform.python_version(), "os": platform.platform(),
             "made": time.strftime("%Y-%m-%d %H:%M:%S %z")}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("about.json", json.dumps(about, indent=2))
        z.writestr("health.json", json.dumps(health, indent=2))
        z.writestr("hardware.json", json.dumps(hardware, indent=2, default=str))
        z.writestr("tandem.yaml", yaml.safe_dump(cfg, sort_keys=False))
        for log in ("tandem.log", "app-window/window.log", "updates/update.log"):
            if (home() / log).is_file():
                z.writestr(f"logs/{Path(log).name}", _scrub(_tail(home() / log)))
        z.writestr("README.txt", "Made by Tandem's Report a problem. It has no chats, memory, keys or tokens.\n"
                                 "Attach it to an issue at https://github.com/kaorii-ako/Tandem/issues\n")
    return out


def check(cfg) -> tuple[list[dict], dict]:
    """Run the health checks (blocking: reads the hardware and pings the model server)."""
    import httpx

    from . import killswitch
    from .system import detect
    try:
        ok = httpx.get(cfg.local.base_url.rstrip("/") + "/models", timeout=2).status_code == 200
    except httpx.HTTPError:
        ok = False
    hw = detect.hardware(cfg.claude.api_key_env)
    return health(cfg, hw, ok, killswitch.engaged()), hw


def health(cfg, hw: dict, model_ok: bool, killed: bool) -> list[dict]:
    """What's wrong right now, in plain words, each with a fix: a Settings section to open or a command to run."""
    out = []
    if killed:
        out.append({"id": "kill", "ok": False, "title": "The kill switch is on",
                    "detail": "No agent runs until you turn it off.", "fix": "release"})
    if cfg.local.model:
        out.append({"id": "model", "ok": model_ok, "title": "Local model " + ("answers" if model_ok else "isn't answering"),
                    "detail": f"{cfg.local.model} at {cfg.local.base_url}" if model_ok else
                    f"Nothing answers at {cfg.local.base_url}. Start it from Models, or run: tandem llama start",
                    "fix": None if model_ok else "models"})
    else:
        out.append({"id": "model", "ok": False, "title": "No local model chosen",
                    "detail": "Pick one in Models; Tandem downloads and runs it.", "fix": "models"})
    g = hw["gpus"][0] if hw.get("gpus") else None
    out.append({"id": "gpu", "ok": bool(g), "title": f"Graphics: {g['name']}" if g else "No graphics card found",
                "detail": f"{g['vram_gb']} GB video memory" if g else
                "Models run on the processor, which is slow. If you have a card, check its driver.", "fix": None})
    free = hw.get("disk", {}).get("free_gb") or 0
    out.append({"id": "disk", "ok": free >= 10, "title": f"{free:.0f} GB free on disk",
                "detail": "Enough room." if free >= 10 else
                f"Under 10 GB free: models and backups may fail. Delete unused models in Models ({home() / 'models'}).",
                "fix": None if free >= 10 else "models"})
    box = hw.get("tools", {})
    sand = box.get("podman") or box.get("docker")
    out.append({"id": "sandbox", "ok": bool(sand), "title": "Sandbox: " + ("podman" if box.get("podman") else "docker" if sand else "none"),
                "detail": "Agent shell commands run in a container." if sand else
                "Without podman, each shell command waits for your OK. Install podman to let agents run tests on their own.",
                "fix": None})
    return out
