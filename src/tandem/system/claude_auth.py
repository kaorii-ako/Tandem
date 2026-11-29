"""Ways to reach Claude without pasting a key:

- account:      sign in to your Anthropic account in the browser (Google sign-in works there) through
                Anthropic's own CLI, `ant auth login`. The SDK reads the stored profile; Tandem never sees
                your password or token.
- google_cloud: Claude on Google Cloud (Anthropic managed). You sign in with Google through
                `gcloud auth application-default login`; billing goes through Google Cloud.
- vertex:       Claude on Google Vertex AI, same Google sign-in.
- api_key:      an API key in an environment variable.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import yaml

from ..config import home

from .. import resources
CATALOG = resources.path("system", "catalog.yaml")
URL = re.compile(r"https://\S+")


# ---------- the ant CLI ----------

def ant_path() -> str | None:
    local = home() / "bin" / "ant"
    if local.exists():
        return str(local)
    return shutil.which("ant")


def install_ant(job=None) -> dict:
    """Download Anthropic's CLI release into ~/.tandem/bin, verified against the release checksums."""
    from .llamacpp import download
    cat = yaml.safe_load(CATALOG.read_text())["ant_cli"]
    v = cat["version"]
    os_name = platform.system().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    if os_name not in ("linux", "darwin"):
        raise RuntimeError("install the Anthropic CLI yourself on this platform")
    url = cat["url"].format(version=v, os=os_name, arch=arch)
    name = url.rsplit("/", 1)[1]
    dl = home() / "downloads"
    sums = download(url.rsplit("/", 1)[0] + f"/ant_{v}_checksums.txt", dl / f"ant_{v}_checksums.txt")
    want = next((l.split()[0] for l in sums.read_text().splitlines() if l.strip().endswith(name)), None)
    tgz = download(url, dl / name, job)
    got = hashlib.sha256(tgz.read_bytes()).hexdigest()
    if not want or got != want:
        tgz.unlink(missing_ok=True)
        raise RuntimeError("checksum mismatch for the Anthropic CLI download")
    bindir = home() / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tgz) as t:
        member = next(m for m in t.getmembers() if Path(m.name).name == "ant" and m.isfile())
        member.name = "ant"
        t.extract(member, bindir, filter="data")
    (bindir / "ant").chmod(0o755)
    tgz.unlink()
    return {"path": str(bindir / "ant"), "version": v}


def anthropic_config_dir() -> Path:
    if os.environ.get("ANTHROPIC_CONFIG_DIR"):
        return Path(os.environ["ANTHROPIC_CONFIG_DIR"]).expanduser()
    if platform.system() == "Windows":
        return Path(os.environ.get("APPDATA", "~")).expanduser() / "Anthropic"
    return Path("~/.config/anthropic").expanduser()


def active_profile(cfg) -> str:
    if cfg.claude.profile:
        return cfg.claude.profile
    f = anthropic_config_dir() / "active_config"
    return f.read_text().strip() if f.exists() and f.read_text().strip() else "default"


def account_signed_in(cfg) -> bool:
    return (anthropic_config_dir() / "credentials" / f"{active_profile(cfg)}.json").exists()


# ---------- Google ----------

def google_adc_present() -> bool:
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        return Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).exists()
    cfgdir = Path(os.environ.get("CLOUDSDK_CONFIG", "~/.config/gcloud")).expanduser()
    return (cfgdir / "application_default_credentials.json").exists()


# ---------- status + sign-in ----------

def status(cfg) -> dict:
    c = cfg.claude
    return {
        "auth": c.auth,
        "api_key": {"env": c.api_key_env, "present": bool(os.environ.get(c.api_key_env))},
        # Anthropic publishes the `ant` CLI for Linux and macOS only, so this sign-in is hidden on Windows
        "account": {"ant": ant_path(), "signed_in": account_signed_in(cfg), "profile": active_profile(cfg),
                    "available": platform.system() != "Windows"},
        "google": {"gcloud": shutil.which("gcloud"), "signed_in": google_adc_present(),
                   "project": c.gcp_project, "workspace_id": c.gcp_workspace_id, "region": c.gcp_region},
    }


def unavailable(cfg) -> str | None:
    """Why the configured sign-in can't be used right now (no network calls)."""
    c = cfg.claude
    if c.auth == "api_key":
        return None if os.environ.get(c.api_key_env) else f"no API key (${c.api_key_env} is unset)"
    if c.auth == "account":
        return None if account_signed_in(cfg) else "not signed in to an Anthropic account (tandem claude login)"
    if not c.gcp_project:
        return "no Google Cloud project configured"
    if c.auth == "google_cloud" and not c.gcp_workspace_id:
        return "no Claude workspace id configured for Google Cloud"
    return None if google_adc_present() else "not signed in to Google Cloud (tandem claude login --google)"


def login(kind: str, job=None, profile: str = "") -> dict:
    """Run the provider's own browser sign-in and stream its output (links) into the job."""
    if kind == "account":
        exe = ant_path() or install_ant(job)["path"]
        argv = [exe, "auth", "login"] + (["--profile", profile] if profile else [])
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    elif kind == "google":
        exe = shutil.which("gcloud")
        if not exe:
            raise RuntimeError("the Google Cloud CLI (gcloud) is not installed: https://cloud.google.com/sdk/docs/install")
        argv, env = [exe, "auth", "application-default", "login"], dict(os.environ)
    else:
        raise ValueError(kind)
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, env=env)
    lines = []
    for line in proc.stdout:
        lines.append(line.rstrip())
        if job:
            m = URL.search(line)
            if m and "url" not in job.result:
                job.result["url"] = m.group(0).rstrip(".,)")
            job.message = line.strip()[:300]
    code = proc.wait(timeout=900)
    if code != 0:
        raise RuntimeError("\n".join(lines[-6:]) or f"sign-in exited with {code}")
    return {"ok": True, **(job.result if job else {})}


async def verify(cfg) -> dict:
    """One free request (list models) proves the credentials work end to end."""
    from ..models.claude import make_client
    try:
        client = make_client(cfg.claude)
        page = await client.models.list(limit=5)
        return {"ok": True, "models": [m.id for m in page.data]}
    except Exception as e:  # report whatever the provider said
        return {"ok": False, "error": f"{e.__class__.__name__}: {e}"[:400]}
