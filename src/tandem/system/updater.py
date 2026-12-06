"""Tandem keeps itself up to date from its GitHub releases.

Each release carries latest.json (version, notes, and per-package URL, size and SHA-256) and latest.json.sig, an
Ed25519 signature over those exact bytes made with a key that lives only in the repository's secrets. Tandem
trusts a release only when the signature checks out against PUBLIC_KEY below, the version is newer than the one
running, and the download matches the manifest's size and SHA-256.

Installing: the database is backed up first, and the new build must open a copy of it (running any migrations)
before anything is replaced. The running service then quits, and `tandem update --finish` (run from the new
build) starts it again and checks that it answers with the new version. If it doesn't within two minutes, the
previous build and the backed-up database are put back.

State lives in <home>/updates/state.json, so the service, the finisher and the CLI all see the same thing.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess

import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .. import resources
from ..config import home

REPOSITORY = "kaorii-ako/Tandem"
MANIFEST_URL = f"https://github.com/{REPOSITORY}/releases/latest/download/latest.json"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=10"
ASSET_PREFIX = f"https://github.com/{REPOSITORY}/releases/download/"
PUBLIC_KEY = "86ef335b61fac4f476af774fc70a95df69da60f068fa73e704eff4b45f5d7f65"  # private half: secret TANDEM_UPDATE_SIGNING_KEY
FLATPAK_APP = "io.github.kaorii_ako.Tandem"
MAX_BYTES = 2_000_000_000
HEALTH_S = 120


class UpdateError(Exception):
    pass


def manifest_url() -> str:
    return os.environ.get("TANDEM_UPDATE_URL") or MANIFEST_URL  # hidden: tests and the fake release server


def channel() -> str:
    from ..config import Problem, load
    try:
        return load().updates.channel
    except (Problem, OSError):
        return "stable"


def _beta_url(c: httpx.Client, s: dict) -> str | None:
    """GitHub's "latest" skips pre-releases; the beta channel takes the newest release of any kind that has a manifest."""
    if os.environ.get("TANDEM_UPDATE_URL"):
        return manifest_url()
    headers = {"If-None-Match": s["list_etag"]} if s.get("list_etag") and s.get("beta_url") else {}
    r = c.get(os.environ.get("TANDEM_RELEASES_API") or RELEASES_API, headers=headers)
    if r.status_code == 304:
        return s["beta_url"]
    r.raise_for_status()
    for rel in r.json():
        url = next((a["browser_download_url"] for a in rel.get("assets", []) if a.get("name") == "latest.json"), None)
        if url and not rel.get("draft"):
            save_state(list_etag=r.headers.get("etag"), beta_url=url)
            return url
    return None


def public_key() -> str:
    return os.environ.get("TANDEM_UPDATE_KEY") or PUBLIC_KEY


def folder() -> Path:
    d = home() / "updates"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def kind() -> str:
    """Which package this is: appimage, flatpak, windows, or source (updates come through git or pip)."""
    if os.environ.get("FLATPAK_ID"):
        return "flatpak"
    if resources.frozen() and os.environ.get("APPIMAGE") and os.path.isfile(os.environ["APPIMAGE"]):
        return "appimage"
    if resources.frozen() and platform.system() == "Windows":
        return "windows"
    return "source"


def version_key(v: str) -> tuple[int, ...]:
    """1.3.0 > 1.3.0-rc.1 > 1.3.0b2 > 1.3.0-beta.1 > 1.3.0a1 > 1.2.9; tag and PEP 440 spellings compare equal."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+){1,3})(?:-?(a|alpha|b|beta|rc)\.?(\d+))?", v.strip())
    if not m:
        raise UpdateError(f"not a version: {v!r}")
    nums = [int(p) for p in m[1].split(".")]
    pre = (3, 0) if not m[2] else ({"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2}[m[2]], int(m[3]))
    return (*nums, *[0] * (4 - len(nums)), *pre)


# ---------- state ----------

def state() -> dict:
    try:
        return json.loads((folder() / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def save_state(**changes) -> dict:
    s = {**state(), **changes}
    tmp = folder() / "state.json.tmp"
    tmp.write_text(json.dumps(s, indent=1))
    os.replace(tmp, folder() / "state.json")
    return s


def _audit(event: str, data: dict) -> None:
    path = home() / "tandem.db"
    if not path.exists():
        return
    try:
        from .. import audit
        conn = sqlite3.connect(path, timeout=10, isolation_level=None)  # not db.connect: it would migrate a rolled-back db
        try:
            audit.log(conn, "updater", event, data)
        finally:
            conn.close()
    except Exception:  # the audit log is a record, never a reason to stop an update or a rollback
        pass


# ---------- checking ----------

def verify(data: bytes, sig_b64: bytes) -> dict:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key())).verify(base64.b64decode(sig_b64.strip()), data)
    except (InvalidSignature, ValueError) as e:
        raise UpdateError("the release's signature doesn't match Tandem's key; ignoring it") from e
    m = json.loads(data)
    version_key(m["version"])
    return m


def _asset_ok(url: str) -> bool:
    if os.environ.get("TANDEM_UPDATE_URL"):  # the test server serves its own files
        return url.startswith(os.environ["TANDEM_UPDATE_URL"].rsplit("/", 1)[0] + "/")
    return url.startswith(ASSET_PREFIX)


def check(client: httpx.Client | None = None) -> dict:
    """Fetch and verify the newest release. Returns the saved state; never raises for network trouble."""
    s = state()
    c = client or httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": f"Tandem/{resources.version()}"})
    try:
        url = _beta_url(c, s) if channel() == "beta" else manifest_url()
        if url is None:
            return save_state(checked_at=time.time(), error="no release has an update manifest yet")
        headers = {"If-None-Match": s["etag"]} if s.get("etag") and s.get("manifest") and s.get("url") == url else {}
        r = c.get(url, headers=headers)
        if r.status_code == 304:
            m = s["manifest"]
        else:
            r.raise_for_status()
            sig = c.get(url + ".sig")
            sig.raise_for_status()
            m = verify(r.content, sig.content)
            s = save_state(etag=r.headers.get("etag"), manifest=m, url=url)
    except httpx.HTTPError as e:
        return save_state(checked_at=time.time(), error=f"couldn't reach GitHub ({type(e).__name__})")
    except (UpdateError, ValueError, KeyError) as e:
        _audit("update_rejected", {"error": str(e)[:300]})
        return save_state(checked_at=time.time(), error=str(e)[:300], manifest=None, etag=None, available=None,
                          installable=False, downloaded=None)
    finally:
        if client is None:
            c.close()
    current = resources.version()
    newer = version_key(m["version"]) > version_key(current)
    asset = (m.get("assets") or {}).get(kind())
    available = m["version"] if newer else None
    direct = version_key(current) >= version_key(m.get("min_version") or "0.0")
    if available and available != s.get("announced"):
        _audit("update_available", {"from": current, "to": available, "kind": kind()})
        s = save_state(announced=available)
    return save_state(checked_at=time.time(), error=None, available=available, notes=m.get("notes", "")[:4000],
                      download_failed=None, install_failed=None,
                      installable=bool(available and asset and direct and kind() != "source"))


# ---------- downloading ----------

def download(client: httpx.Client | None = None) -> Path:
    s = state()
    m, k = s.get("manifest") or {}, kind()
    a = (m.get("assets") or {}).get(k)
    if not s.get("available") or not a:
        raise UpdateError("no update to download")
    if not _asset_ok(a["url"]) or not 0 < int(a["size"]) <= MAX_BYTES:
        raise UpdateError("the release points somewhere Tandem doesn't download from")
    dest = folder() / f"Tandem-{m['version']}.{k}"
    if dest.exists() and dest.stat().st_size == a["size"] and _sha256(dest) == a["sha256"]:
        return dest
    part = dest.with_name(dest.name + ".part")
    h, n = hashlib.sha256(), 0
    c = client or httpx.Client(timeout=60, follow_redirects=True)
    try:
        with c.stream("GET", a["url"]) as r, open(part, "wb") as f:
            r.raise_for_status()
            for chunk in r.iter_bytes(1 << 20):
                n += len(chunk)
                if n > a["size"]:
                    raise UpdateError("the download is bigger than the release says")
                h.update(chunk)
                f.write(chunk)
    except httpx.HTTPError as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"the download failed ({type(e).__name__}); it will be tried again") from e
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    finally:
        if client is None:
            c.close()
    if n != a["size"] or h.hexdigest() != a["sha256"].lower():
        part.unlink(missing_ok=True)
        _audit("update_failed", {"to": m["version"], "error": "checksum mismatch"})
        raise UpdateError("the download doesn't match the release's checksum; deleted it")
    os.replace(part, dest)
    save_state(downloaded=str(dest))
    _audit("update_downloaded", {"to": m["version"], "bytes": n})
    return dest


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- installing ----------

def backup_db(version: str) -> Path | None:
    src = home() / "tandem.db"
    if not src.exists():
        return None
    dest = folder() / f"tandem-{version}.db"
    a, b = sqlite3.connect(src), sqlite3.connect(dest)
    try:
        a.backup(b)  # consistent even while the service writes
    finally:
        a.close()
        b.close()
    return dest


def _run(argv: list[str], timeout: float = 300, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **kw)


def _host(argv: list[str]) -> list[str]:
    return ["flatpak-spawn", "--host", *argv] if os.environ.get("FLATPAK_ID") else argv


def _check_build(cmd: list[str], db: Path | None, env: dict | None = None) -> None:
    """The new build starts, reports its bundled files, and opens a copy of your database (running migrations)."""
    args = ["selftest"] + (["--db", str(db)] if db else [])
    r = _run([*cmd, *args], env=env)
    if r.returncode:
        raise UpdateError(f"the new version failed its self-test, so nothing was changed: {(r.stdout + r.stderr)[-400:]}")


def prepare(port: int) -> dict:
    """Everything that can fail before the running build is touched. Returns the pending record."""
    s = state()
    new = Path(s.get("downloaded") or "")
    if not new.is_file():
        new = download()
    k, current, target = kind(), resources.version(), s["manifest"]["version"]
    backup = backup_db(current)
    trial = None
    if backup:
        trial = folder() / "migration-check.db"
        shutil.copy(backup, trial)
    pending = {"from": current, "to": target, "kind": k, "port": port, "db_backup": str(backup) if backup else None,
               "artifact": str(new), "started": time.time()}
    if k == "appimage":
        target_path = Path(os.environ["APPIMAGE"])
        new.chmod(0o755)
        env = {**os.environ, "APPIMAGE_EXTRACT_AND_RUN": "1", "TANDEM_HOME": str(folder() / "trial-home")}
        env.pop("APPIMAGE", None)
        _check_build([str(new)], trial, env)
        previous = target_path.with_name(target_path.name + ".previous")
        staged = target_path.with_name(target_path.name + ".new")
        try:  # os.replace can't cross filesystems, and a read-only folder must fail here, before anything changes
            shutil.copy2(target_path, previous)
            shutil.copy2(new, staged)
        except OSError as e:
            staged.unlink(missing_ok=True)
            raise UpdateError(f"Tandem can't write next to {target_path} ({e.strerror}); "
                              "download the new version from the release page instead") from e
        pending |= {"path": str(target_path), "previous": str(previous), "staged": str(staged)}
    elif k == "flatpak":
        r = _run(_host(["flatpak", "info", "--user", "--show-commit", FLATPAK_APP]))
        pending["previous_commit"] = r.stdout.strip() or None
        prev = Path(s.get("installed_artifact") or "")
        pending["previous"] = str(prev) if prev.is_file() else None
    elif k == "windows":
        prev = Path(s.get("installed_artifact") or "")
        pending["previous"] = str(prev) if prev.is_file() else None
    else:
        raise UpdateError("this copy runs from source; update it with git pull")
    if trial:
        trial.unlink(missing_ok=True)
    save_state(pending=pending, last_error=None)
    return pending


def swap(pending: dict) -> list[str]:
    """Put the new build in place and return the argv that finishes the update once the service has quit."""
    # in the Flatpak the finisher runs in a new sandbox, where this process's pid means nothing: it waits for the port
    finish = ["update", "--finish", *(() if pending["kind"] == "flatpak" else ("--pid", str(os.getpid()))),
              "--port", str(pending["port"])]
    if pending["kind"] == "appimage":
        os.replace(pending.get("staged") or pending["artifact"], pending["path"])
        return [pending["path"], *finish]
    if pending["kind"] == "flatpak":
        r = _run(_host(["flatpak", "install", "--user", "-y", "--noninteractive", "--reinstall", "--bundle",
                        pending["artifact"]]), timeout=900)
        if r.returncode:
            raise UpdateError(f"flatpak couldn't install the update: {(r.stdout + r.stderr)[-400:]}")
        from .desktop import self_argv
        return self_argv(*finish)
    # Windows: the installer closes Tandem, replaces it, then runs `tandem.com update --finish` (see the .iss)
    subprocess.Popen([pending["artifact"], "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      f"/LOG={folder() / 'installer.log'}"], **_detached())
    return []


def _detached() -> dict:
    from .procs import spawn_kwargs
    return {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
            **spawn_kwargs(detached=True)}


def begin(port: int, quit_service) -> dict:
    """Install now: check, back up, swap, then quit the service so the finisher can restart it."""
    pending = prepare(port)
    _audit("update_started", {k: pending[k] for k in ("from", "to", "kind")})
    try:
        finisher = swap(pending)
    except Exception as e:
        save_state(pending=None, last_error=str(e)[:400])
        _audit("update_failed", {"to": pending["to"], "error": str(e)[:300]})
        raise
    if finisher:
        log = open(folder() / "finish.log", "a")  # noqa: SIM115 (the child owns it)
        from .procs import spawn_kwargs
        subprocess.Popen(finisher, stdout=log, stderr=log, stdin=subprocess.DEVNULL, **spawn_kwargs(detached=True))
    quit_service()
    return pending


def _healthy(port: int, version: str, timeout: float) -> bool:
    from . import desktop
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            r = httpx.get(desktop.daemon_url(port) + "/api/status", headers={"X-Tandem-Token": desktop._token()},
                          timeout=3)
            if r.status_code == 200 and r.json().get("version") == version:
                return True
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(1)
    return False


def _wait_gone(pid: int | None, port: int, timeout: float = 60) -> None:
    from .desktop import up
    from .procs import pid_alive
    t0 = time.monotonic()
    while (pid_alive(pid) if pid else up(port)) and time.monotonic() - t0 < timeout:
        time.sleep(0.25)


def _stop_service(port: int) -> None:
    from . import desktop
    try:
        httpx.post(desktop.daemon_url(port) + "/api/quit", headers={"X-Tandem-Token": desktop._token()}, json={},
                   timeout=5)
    except httpx.HTTPError:
        pass
    from .. import killswitch
    _wait_gone(None if os.environ.get("FLATPAK_ID") else killswitch.daemon_pid(), port, 30)


def finish(pid: int | None, port: int, health_s: float = HEALTH_S) -> bool:
    """Run by the new build after the old service quit: start it, check it, or roll everything back."""
    from . import desktop
    s = state()
    pending = s.get("pending")
    if not pending:
        return True
    _wait_gone(pid, port)
    desktop.ensure_daemon(port)
    if _healthy(port, pending["to"], health_s):
        save_state(pending=None, last_pending=pending, available=None, downloaded=None, when=None,
                   installed_artifact=pending["artifact"] if pending["kind"] != "appimage" else None,
                   last_update={"from": pending["from"], "to": pending["to"], "at": time.time(), "ok": True})
        _audit("update_applied", {"from": pending["from"], "to": pending["to"], "kind": pending["kind"]})
        return True
    _stop_service(port)
    rollback(pending, why=f"version {pending['to']} didn't start properly")
    if pending["kind"] == "appimage":
        subprocess.Popen([pending["path"], "up", "--port", str(port)], **_detached())
    elif pending["kind"] == "flatpak":
        from .desktop import daemon_argv
        subprocess.Popen(daemon_argv(port), **_detached())
    return False


def rollback(pending: dict | None = None, why: str = "you asked") -> bool:
    """Put back the previous build and the database as it was before the update."""
    s = state()
    pending = pending or s.get("pending") or s.get("last_pending") or {}
    if not pending:
        raise UpdateError("there is no earlier version to go back to")
    restored_app = False
    prev = pending.get("previous")
    try:
        if pending.get("kind") == "appimage" and prev and Path(prev).is_file():
            tmp = Path(pending["path"]).with_name(Path(pending["path"]).name + ".rollback")
            shutil.copy2(prev, tmp)
            os.replace(tmp, pending["path"])
            restored_app = True
        elif pending.get("kind") == "flatpak":
            if prev and Path(prev).is_file():
                restored_app = _run(_host(["flatpak", "install", "--user", "-y", "--noninteractive", "--reinstall",
                                           "--bundle", prev]), timeout=900).returncode == 0
            elif pending.get("previous_commit"):
                restored_app = _run(_host(["flatpak", "update", "--user", "-y", "--noninteractive",
                                           f"--commit={pending['previous_commit']}", FLATPAK_APP]),
                                    timeout=900).returncode == 0
        elif pending.get("kind") == "windows" and prev and Path(prev).is_file():
            restored_app = _run([prev, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=900).returncode == 0
    except (OSError, subprocess.SubprocessError):
        restored_app = False
    restored_db = False
    db = home() / "tandem.db"
    if pending.get("db_backup") and Path(pending["db_backup"]).is_file() and _schema(db) > _schema(Path(pending["db_backup"])):
        # only when the new version changed the format; otherwise keep what happened since the update
        for extra in ("-wal", "-shm"):
            Path(str(db) + extra).unlink(missing_ok=True)
        shutil.copy2(pending["db_backup"], db)
        restored_db = True
    msg = (f"Tandem went back to {pending.get('from')} because {why}." if restored_app else
           f"Tandem couldn't put {pending.get('from')} back by itself ({why}); reinstall it from "
           f"https://github.com/{REPOSITORY}/releases/tag/v{pending.get('from')}.")
    save_state(pending=None, last_pending=None, available=pending.get("to"), downloaded=None,
               skip=pending.get("to"), last_error=msg,
               last_update={"from": pending.get("from"), "to": pending.get("to"), "at": time.time(), "ok": False,
                            "rolled_back": restored_app, "db_restored": restored_db})
    _audit("update_rolled_back", {"from": pending.get("to"), "to": pending.get("from"), "why": why,
                                  "app_restored": restored_app, "db_restored": restored_db})
    return restored_app


def _schema(path: Path) -> int:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return 1 << 30  # unreadable: treat as changed, so the backup goes back


# ---------- when ----------

def next_night(now: datetime | None = None) -> float:
    now = now or datetime.now()
    t = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t.timestamp()


def due(daemon, mode: str, idle_min: float = 10) -> bool:
    """Is it a good moment to install? Never while a task runs."""
    s = state()
    if not s.get("available") or not s.get("installable") or s.get("skip") == s.get("available") or daemon.running:
        return False
    when = s.get("when")
    if when == "now":
        return True
    if _approvals_waiting(daemon):
        return False
    if isinstance(when, (int, float)):
        return time.time() >= when
    return mode == "auto" and time.time() - daemon.last_activity >= idle_min * 60


def _approvals_waiting(daemon) -> bool:
    try:
        return bool(daemon.conn.execute("SELECT 1 FROM approvals WHERE status='pending' LIMIT 1").fetchone())
    except sqlite3.Error:
        return True


class Updater:
    """Background loop in the service: check every few hours, download, and install at a quiet moment."""

    def __init__(self, daemon, quit_service=None, port: int = 7777):
        self.d, self.quit, self.port = daemon, quit_service, port

    async def tick(self) -> None:
        import asyncio
        cfg = self.d.cfg.updates
        s = state()
        if cfg.mode != "off" and time.time() - (s.get("checked_at") or 0) >= cfg.check_hours * 3600:
            s = await asyncio.to_thread(check)
        if ((cfg.mode != "off" or s.get("when")) and s.get("installable") and s.get("skip") != s.get("available")
                and not s.get("downloaded") and not s.get("download_failed")):  # a bad download waits for the next check, not the next minute
            try:
                await asyncio.to_thread(download)
            except UpdateError as e:
                save_state(last_error=str(e), download_failed=True)
        if self.quit and state().get("downloaded") and not state().get("install_failed") and due(self.d, cfg.mode):
            save_state(when=None)
            self.d.holding = True
            try:
                await asyncio.to_thread(begin, self.port, self.quit)
            except Exception as e:  # nothing was replaced: prepare() and swap() fail before the switch
                self.d.holding = False
                save_state(last_error=str(e)[:400], install_failed=True)  # don't retry every idle spell; the next check can
            return
        s = state()
        if self.d.holding and (s.get("when") != "now" or s.get("download_failed") or s.get("install_failed") or not s.get("installable")
                               or s.get("skip") == s.get("available")):
            self.d.holding = False  # "Update now" can't happen after all: let tasks start again

    async def run(self) -> None:
        import asyncio
        await asyncio.sleep(30)  # let startup settle; a finisher may still be checking this very service
        while True:
            try:
                await self.tick()
            except Exception as e:
                save_state(last_error=f"update check failed: {e!r}"[:400])
            await asyncio.sleep(60)


def view() -> dict:
    """What the app shows: the current version, any update, and how the last one went."""
    s = state()
    return {"version": resources.version(), "kind": kind(), "available": s.get("available"),
            "notes": s.get("notes"), "installable": bool(s.get("installable")), "downloaded": bool(s.get("downloaded")),
            "when": s.get("when"), "checked_at": s.get("checked_at"), "error": s.get("error") or s.get("last_error"),
            "last_update": s.get("last_update"),
            "news": s.get("last_update") if (s.get("last_update") or {}).get("at") != s.get("seen") else None, "skipped": s.get("skip") == s.get("available") and bool(s.get("skip")),
            "can_rollback": bool((s.get("last_pending") or {}).get("previous")
                                 or (s.get("last_pending") or {}).get("previous_commit"))}
