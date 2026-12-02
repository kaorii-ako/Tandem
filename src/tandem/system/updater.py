"""Verified in-place updates for the standalone Linux AppImage release."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import stat
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

REPOSITORY = "kaorii-ako/Tandem"
RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_ASSET_BYTES = 2_000_000_000
TRANSPORT = None  # tests inject an httpx.MockTransport
_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}$")
_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")


def version_key(value: str) -> tuple[int, ...] | None:
    if not _VERSION.fullmatch(value or ""):
        return None
    parts = [int(part) for part in value.split(".")]
    return tuple((parts + [0] * 4)[:4])


def appimage_update_supported(path: str | os.PathLike | None) -> bool:
    """Only update a writable, directly launched x86_64 AppImage, never Flatpak or a symlink."""
    if not path or not platform.system() == "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        return False
    p = Path(path)
    if os.environ.get("FLATPAK_ID") or p.is_symlink() or not p.is_file():
        return False
    return os.access(p.parent, os.W_OK)


def _asset(release: dict, name: str) -> dict | None:
    return next((a for a in release.get("assets", []) if a.get("name") == name), None)


def _release_url(value: str) -> str:
    parts = urlsplit(value or "")
    if (parts.scheme != "https" or parts.hostname != "github.com"
            or not parts.path.startswith(f"/{REPOSITORY}/releases/download/")):
        raise ValueError("the release contains an unexpected asset URL")
    return value


def _github_asset_response(response: httpx.Response) -> None:
    host = (response.url.host or "").lower()
    if host != "github.com" and not host.endswith(".githubusercontent.com"):
        raise ValueError("GitHub redirected the release asset to an unexpected host")


def _download_checksum(client: httpx.Client, assets: list[dict], image_name: str, expected_digest: str) -> None:
    checksum_asset = next((a for a in assets if a.get("name") == image_name + ".sha256"), None)
    if not checksum_asset:
        raise ValueError("the release has no AppImage SHA-256 checksum")
    response = client.get(_release_url(checksum_asset.get("browser_download_url", "")))
    response.raise_for_status()
    _github_asset_response(response)
    fields = response.text.strip().split()
    if len(fields) < 2 or fields[1].lstrip("*") != image_name or not _SHA256.fullmatch(fields[0]):
        raise ValueError("the release checksum file is malformed")
    if fields[0].lower() != expected_digest:
        raise ValueError("the release checksum disagrees with GitHub's asset digest")


def check_and_install(path: str | os.PathLike, current_version: str,
                      *, transport=None, run=subprocess.run) -> str | None:
    """Download, verify, smoke-test and atomically replace an AppImage when a newer stable release exists."""
    destination = Path(path)
    if not appimage_update_supported(destination):
        return None

    current = version_key(current_version)
    if current is None:
        return None

    with httpx.Client(transport=transport if transport is not None else TRANSPORT, timeout=60,
                      follow_redirects=True, headers={"Accept": "application/vnd.github+json",
                                                     "X-GitHub-Api-Version": "2022-11-28"}) as client:
        release_response = client.get(RELEASE_URL)
        release_response.raise_for_status()
        release = release_response.json()
        version = str(release.get("tag_name", "")).removeprefix("v")
        latest = version_key(version)
        if release.get("draft") or release.get("prerelease") or latest is None or latest <= current:
            return None

        name = f"Tandem-{version}-x86_64.AppImage"
        image_asset = _asset(release, name)
        digest = str((image_asset or {}).get("digest", ""))
        match = re.fullmatch(r"sha256:([a-fA-F0-9]{64})", digest)
        if not image_asset or not match or not image_asset.get("browser_download_url"):
            raise ValueError("the release is missing a GitHub SHA-256 digest for its AppImage")
        expected_digest = match.group(1).lower()
        expected_size = int(image_asset.get("size") or 0)
        if not 0 < expected_size <= MAX_ASSET_BYTES:
            raise ValueError("the release AppImage has an invalid size")
        _download_checksum(client, release.get("assets", []), name, expected_digest)

        stage = destination.with_name(f".{destination.name}.{version}.update")
        if stage.is_symlink() or (stage.exists() and not stage.is_file()):
            raise ValueError(f"an update staging file already exists at {stage}")
        if stage.exists():
            if time.time() - stage.stat().st_mtime < 60 * 60:
                raise ValueError(f"an update is already staged at {stage}")
            stage.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(stage, flags, 0o700)
        digest_ctx = hashlib.sha256()
        size = 0
        try:
            with os.fdopen(fd, "wb") as out:
                with client.stream("GET", _release_url(image_asset["browser_download_url"])) as response:
                    response.raise_for_status()
                    _github_asset_response(response)
                    for chunk in response.iter_bytes(1024 * 1024):
                        size += len(chunk)
                        if size > expected_size or size > MAX_ASSET_BYTES:
                            raise ValueError("downloaded AppImage exceeds its published size")
                        digest_ctx.update(chunk)
                        out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if size != expected_size or digest_ctx.hexdigest() != expected_digest:
                raise ValueError("downloaded AppImage failed its SHA-256/size check")

            mode = stat.S_IMODE(destination.stat().st_mode) | 0o111
            os.chmod(stage, mode)
            env = {"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home()),
                   "APPIMAGE_EXTRACT_AND_RUN": "1"}
            smoke = run([str(stage), "--version"], env=env, capture_output=True, text=True, timeout=45)
            if smoke.returncode or f"tandem {version}".casefold() not in (smoke.stdout or "").casefold():
                raise ValueError("the downloaded AppImage did not pass its version smoke test")
            os.replace(stage, destination)
            return version
        except BaseException:
            stage.unlink(missing_ok=True)
            raise
