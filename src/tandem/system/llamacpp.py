"""Tandem-managed llama.cpp: picks the right prebuilt for your hardware, downloads quantized GGUF
models from Hugging Face (resumable, SHA-256 verified), and runs llama-server on 127.0.0.1."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import httpx
import yaml

from ..config import home
from . import detect, procs

from .. import resources
CATALOG = resources.path("system", "catalog.yaml")


def catalog() -> dict:
    return yaml.safe_load(CATALOG.read_text())


def root() -> Path:
    return home() / "llamacpp"


def models_dir() -> Path:
    return home() / "models"


# ---------- which build ----------

def _nvidia_driver_major() -> int | None:
    out = detect._run("nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader")
    m = re.match(r"(\d+)", out.strip())
    return int(m.group(1)) if m else None


def pick_build(info: dict | None = None) -> dict:
    """Return {variant, assets[], why} for this machine."""
    tag = catalog()["llamacpp"]["tag"]
    system, arch = platform.system(), platform.machine().lower()
    gpus = (info or {}).get("gpus") or detect._gpus(None)
    vendor = gpus[0]["vendor"] if gpus else None
    if system == "Darwin":
        v = "macos-arm64" if arch in ("arm64", "aarch64") else "macos-x64"
        return {"variant": v, "assets": [f"llama-{tag}-bin-{v}.tar.gz"], "why": "Metal build for macOS"}
    if system == "Windows":
        return _pick_windows(tag, arch, vendor)
    if system != "Linux":
        raise RuntimeError(f"managed llama.cpp supports Linux, macOS and Windows, not {system}")
    if arch in ("aarch64", "arm64"):
        v = "ubuntu-vulkan-arm64" if detect._has_command("vulkaninfo") else "ubuntu-arm64"
        return {"variant": v, "assets": [f"llama-{tag}-bin-{v}.tar.gz"], "why": "ARM64 build"}
    if vendor == "nvidia":
        drv = _nvidia_driver_major() or 0
        cuda = "13.5" if drv >= 580 else "12.8"
        v = f"ubuntu-cuda-{cuda}-x64"
        return {"variant": v, "assets": [f"llama-{tag}-bin-{v}.tar.gz", f"cudart-llama-{tag}-bin-{v}.tar.gz"],
                "why": f"CUDA {cuda} build for your NVIDIA GPU (driver {drv})"}
    if vendor in ("amd", "intel") or detect._has_command("vulkaninfo"):
        return {"variant": "ubuntu-vulkan-x64", "assets": [f"llama-{tag}-bin-ubuntu-vulkan-x64.tar.gz"],
                "why": "Vulkan build (works on AMD and Intel GPUs)"}
    return {"variant": "ubuntu-x64", "assets": [f"llama-{tag}-bin-ubuntu-x64.tar.gz"], "why": "CPU build"}


def _pick_windows(tag: str, arch: str, vendor: str | None) -> dict:
    """Windows x64 prebuilts from the same pinned release: CUDA (plus its runtime zip), Vulkan, or CPU."""
    w = catalog()["llamacpp"].get("windows", {})
    if arch not in ("amd64", "x86_64"):
        v = "win-cpu-arm64"
        return {"variant": v, "assets": [w.get("arm64", "llama-{tag}-bin-win-cpu-arm64.zip").format(tag=tag)], "why": "ARM64 CPU build"}
    if vendor == "nvidia":
        drv = _nvidia_driver_major() or 0
        cuda = w.get("cuda_new", "13.1") if drv >= 580 else w.get("cuda", "12.4")
        v = f"win-cuda-{cuda}-x64"
        return {"variant": v, "assets": [f"llama-{tag}-bin-{v}.zip", w.get("cudart", "cudart-llama-bin-{v}.zip").format(v=v, tag=tag)],
                "why": f"CUDA {cuda} build for your NVIDIA GPU (driver {drv})"}
    if vendor in ("amd", "intel"):
        return {"variant": "win-vulkan-x64", "assets": [f"llama-{tag}-bin-win-vulkan-x64.zip"],
                "why": "Vulkan build (works on AMD and Intel GPUs)"}
    return {"variant": "win-cpu-x64", "assets": [f"llama-{tag}-bin-win-cpu-x64.zip"], "why": "CPU build"}


EXE = ".exe" if procs.WINDOWS else ""


def install_dir(variant: str) -> Path:
    return root() / f"{catalog()['llamacpp']['tag']}-{variant}"


def lib_dirs(binary: Path) -> list[str]:
    """The binary's folder plus sibling folders of the same install (e.g. the CUDA runtime)."""
    dirs = [str(binary.parent)]
    if root() in binary.parents:
        install = next(p for p in binary.parents if p.parent == root())
        dirs += [str(d) for d in install.iterdir() if d.is_dir() and (any(d.glob("*.so*")) or any(d.glob("*.dll")))]
    return list(dict.fromkeys(dirs))


def devices(binary: Path | None = None) -> str:
    binary = binary or server_binary()
    if not binary:
        return ""
    r = subprocess.run([str(binary), "--list-devices"], capture_output=True, text=True, env=_env(binary), timeout=30)
    return r.stdout + r.stderr


def _env(binary: Path) -> dict:
    """Where the server finds its shared libraries: LD_LIBRARY_PATH on Linux, PATH (DLL search) on Windows."""
    var, sep = ("PATH", ";") if procs.WINDOWS else ("LD_LIBRARY_PATH", ":")
    inherited = os.environ.get(var, "")
    if not procs.WINDOWS:
        # PyInstaller prepends its bundled libraries to LD_LIBRARY_PATH and saves the host path here.
        inherited = os.environ.get("LD_LIBRARY_PATH_ORIG", inherited)
    paths = lib_dirs(binary)
    if inherited:
        paths.append(inherited)
    return {**os.environ, var: sep.join(paths)}


def server_binary() -> Path | None:
    """Tandem's own install first, then one on PATH."""
    if root().exists():
        for d in sorted((x for x in root().iterdir() if x.is_dir()), reverse=True):
            for p in d.rglob("llama-server" + EXE):
                if os.access(p, os.X_OK):
                    return p
    found = shutil.which("llama-server")
    return Path(found) if found else None


# ---------- downloads ----------

def download(url: str, dest: Path, job=None, sha256: str | None = None, expected: int | None = None) -> Path:
    """Resumable streaming download to dest (via dest.part). Verifies size and SHA-256 when known."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (not expected or dest.stat().st_size == expected):
        return dest
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    h = hashlib.sha256()
    if have and sha256:  # re-hash what we already have so the final digest covers the whole file
        with open(part, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    headers = {"User-Agent": "Tandem/0.2"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(60, read=120)) as r:
        if r.status_code == 416:  # already complete
            r.close()
        else:
            r.raise_for_status()
            if have and r.status_code != 206:  # server ignored Range: start over
                have, h = 0, hashlib.sha256()
            total = int(r.headers.get("content-length", 0)) + have
            if job:
                job.total, job.done = expected or total, have
            with open(part, "ab" if have else "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    if job and job.cancelled:
                        raise RuntimeError("cancelled")
                    f.write(chunk)
                    if sha256:
                        h.update(chunk)
                    if job:
                        job.done += len(chunk)
    if expected and part.stat().st_size != expected:
        raise RuntimeError(f"download incomplete: {part.stat().st_size} of {expected} bytes")
    if sha256 and h.hexdigest() != sha256:
        part.unlink()
        raise RuntimeError("checksum mismatch; the partial file was removed, try again")
    part.rename(dest)
    return dest


def _safe_extract(archive: Path, into: Path) -> None:
    into.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":  # Windows builds
        import zipfile
        top = into.resolve()
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                dest = (into / m.filename).resolve()
                if m.filename.startswith(("/", "\\")) or (dest != top and top not in dest.parents):
                    raise RuntimeError(f"refusing to extract {m.filename!r} outside the install folder")
            z.extractall(into)
        return
    with tarfile.open(archive) as t:
        t.extractall(into, filter="data")  # refuses absolute paths, .. and device files


def release_digests(tag: str) -> dict[str, str]:
    """SHA-256 of each asset of the pinned llama.cpp release, as GitHub publishes it ("digest": "sha256:...")."""
    try:
        r = httpx.get(f"https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/{tag}", timeout=30,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "Tandem"}, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError:
        return {}
    return {a["name"]: a["digest"].split(":", 1)[1] for a in r.json().get("assets", [])
            if str(a.get("digest") or "").startswith("sha256:")}


def install(job=None, info: dict | None = None) -> dict:
    build = pick_build(info)
    cat = catalog()["llamacpp"]
    dest = install_dir(build["variant"])
    if job:
        job.message = build["why"]
    digests = release_digests(cat["tag"])
    for asset in build["assets"]:
        want = digests.get(asset) or (cat.get("sha256") or {}).get(asset)
        if not want:
            raise RuntimeError(f"no published SHA-256 for {asset}; not installing an unverified build")
        tgz = root() / "downloads" / asset
        download(cat["url"].format(tag=cat["tag"], asset=asset), tgz, job, sha256=want)
        _safe_extract(tgz, dest)
        tgz.unlink()
    binary = server_binary()
    if not binary:
        raise RuntimeError("llama-server was not found in the downloaded build")
    devs = devices(binary)
    gpu = "CUDA" in devs or "Vulkan" in devs or "Metal" in devs or "ROCm" in devs
    return {"binary": str(binary), "variant": build["variant"], "why": build["why"], "gpu_visible": gpu,
            "devices": devs.strip()[-400:]}


def hf_file_info(repo: str, path: str) -> dict:
    """Size and LFS sha256 for a file in a Hugging Face repo."""
    r = httpx.get(f"https://huggingface.co/api/models/{repo}/tree/main", params={"recursive": "true"}, timeout=30)
    r.raise_for_status()
    for f in r.json():
        if f["path"] == path:
            return {"size": f.get("size"), "sha256": (f.get("lfs") or {}).get("oid")}
    raise FileNotFoundError(f"{path} not found in {repo}")


def model_path(entry: dict) -> Path:
    return models_dir() / entry["file"]


def download_model(entry: dict, job=None) -> dict:
    meta = hf_file_info(entry["repo"], entry["file"])
    models_dir().mkdir(parents=True, exist_ok=True)
    part = model_path(entry).with_name(entry["file"] + ".part")
    need = (meta["size"] or 0) - (part.stat().st_size if part.exists() else 0)
    free = shutil.disk_usage(models_dir()).free
    if need > free - 1_000_000_000:  # keep 1 GB spare
        raise RuntimeError(f"not enough disk space: {entry['name']} needs {need / 1e9:.1f} GB, "
                           f"{free / 1e9:.1f} GB free in {models_dir()}")
    url = f"https://huggingface.co/{entry['repo']}/resolve/main/{entry['file']}"
    p = download(url, model_path(entry), job, sha256=meta["sha256"], expected=meta["size"])
    return {"path": str(p), "size": p.stat().st_size}


def installed_models() -> list[dict]:
    d = models_dir()
    if not d.exists():
        return []
    return [{"name": p.stem, "file": p.name, "path": str(p), "size_gb": round(p.stat().st_size / 1e9, 1)}
            for p in sorted(d.glob("*.gguf"))]


# ---------- the server ----------

def pid_file(port: int) -> Path:
    return root() / f"server-{port}.pid"


def log_file(port: int) -> Path:
    return root() / f"server-{port}.log"


def running_pid(port: int) -> int | None:
    try:
        pid = int(pid_file(port).read_text())
    except (OSError, ValueError):
        return None
    return pid if procs.pid_alive(pid) else None


def server_args(binary: Path, model: Path, port: int, alias: str, *, ctx: int, gpu_layers: int | None = None,
                cpu_moe: bool = False, embedding: bool = False) -> list[str]:
    """llama-server's --fit (on by default) places layers and MoE experts to fit your VRAM, so we only
    pass -ngl / --cpu-moe when the user overrides them."""
    args = [str(binary), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "--alias", alias,
            "-c", str(ctx)]
    if ctx > 262144:
        if alias.casefold() != "qwen3.6-35b-a3b":
            raise ValueError("1M context with YaRN is only configured for qwen3.6-35b-a3b")
        # Qwen3.6 trains at 262,144 tokens; YaRN extends to ~1.01M. Q8 KV cache keeps
        # the long-context cache materially smaller, but still requires substantial RAM/VRAM.
        args += ["--rope-scaling", "yarn", "--rope-scale", f"{ctx / 262144:.8g}",
                 "--yarn-orig-ctx", "262144", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0"]
    if gpu_layers is not None:
        args += ["-ngl", str(gpu_layers)]
    if embedding:
        args += ["--embedding"]
    else:
        args += ["--jinja"]  # chat templates with tool calling
        if cpu_moe:
            args += ["--cpu-moe"]
    return args


def start(model: Path, port: int, alias: str, *, ctx: int = 32768, gpu_layers: int | None = None,
          cpu_moe: bool = False, embedding: bool = False) -> int:
    if running_pid(port):
        stop(port)
    binary = server_binary()
    if not binary:
        raise RuntimeError("llama.cpp is not installed (tandem llama install)")
    if not model.exists():
        raise FileNotFoundError(f"model file missing: {model}")
    root().mkdir(parents=True, exist_ok=True)
    log = open(log_file(port), "w")  # noqa: SIM115 (the child owns it)
    proc = subprocess.Popen(server_args(binary, model, port, alias, ctx=ctx, gpu_layers=gpu_layers,
                                        cpu_moe=cpu_moe, embedding=embedding),
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=_env(binary),
                            **procs.spawn_kwargs())
    pid_file(port).write_text(str(proc.pid))
    return proc.pid


def wait_ready(port: int, timeout: float = 600, job=None) -> None:
    """llama-server answers /health with 503 while loading, 200 when ready."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if not running_pid(port):
            tail = log_file(port).read_text()[-1500:] if log_file(port).exists() else ""
            raise RuntimeError(f"llama-server exited while loading:\n{tail}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if job:
            job.message = f"loading model ({int(time.monotonic() - t0)}s)"
        time.sleep(1)
    raise TimeoutError("llama-server did not become ready in time")


def stop(port: int) -> bool:
    pid = running_pid(port)
    if not pid:
        return False
    procs.stop_tree(pid, grace_s=5.0)  # SIGTERM to the group, or taskkill /T; forced after 5 s
    pid_file(port).unlink(missing_ok=True)
    return True


def plan(entry: dict, info: dict) -> dict:
    """How to run this model here: all on GPU, MoE experts in RAM, or partial offload."""
    b = detect.memory_budget(info)
    need = entry["size_gb"] + 1.0
    if need <= b["fast"]:
        return {"cpu_moe": False, "gpu_layers": 999, "how": "fully on the GPU"}
    if entry.get("moe") and b["fast"]:
        return {"cpu_moe": True, "gpu_layers": 999, "how": "attention on the GPU, experts in system RAM"}
    if b["fast"]:
        frac = max(0.0, (b["fast"] - 1.0) / entry["size_gb"])
        return {"cpu_moe": False, "gpu_layers": max(1, int(frac * 64)), "how": f"about {int(frac * 100)}% on the GPU"}
    return {"cpu_moe": False, "gpu_layers": 0, "how": "on the CPU"}


# ---------- what the daemon calls ----------

def resolve_gguf(name_or_path: str) -> Path:
    """A catalog name, a file name in ~/.tandem/models, or a path."""
    if not name_or_path:
        raise FileNotFoundError("no model file configured")
    for section in ("chat", "embed"):
        for e in catalog()[section]:
            if e["name"] == name_or_path:
                return model_path(e)
    p = Path(name_or_path).expanduser()
    return p if p.is_absolute() or p.exists() else models_dir() / name_or_path


def ensure_running(cfg, job=None) -> dict:
    """Start the managed chat (and embedding) servers if they aren't up. Idempotent."""
    loc = cfg.local
    started = {}
    if not running_pid(loc.port):
        start(resolve_gguf(loc.gguf), loc.port, loc.model, ctx=loc.ctx, gpu_layers=loc.gpu_layers, cpu_moe=loc.cpu_moe)
        started["chat"] = loc.port
    if loc.embed_gguf and not running_pid(loc.embed_port):
        start(resolve_gguf(loc.embed_gguf), loc.embed_port, loc.embed_model, ctx=2048, embedding=True)
        started["embed"] = loc.embed_port
    wait_ready(loc.port, job=job)
    if loc.embed_gguf:
        wait_ready(loc.embed_port, job=job)
    return started


def stop_all(cfg) -> None:
    """Signal both servers first, then wait, so shutdown takes one grace period, not two."""
    ports = [p for p in (cfg.local.port, cfg.local.embed_port) if running_pid(p)]
    for p in ports:
        pid = running_pid(p)
        if pid:
            procs.terminate_tree(pid)
    for p in ports:
        stop(p)
