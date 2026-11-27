"""Read-only machine detection for onboarding. Nothing here leaves the machine."""
from __future__ import annotations

import asyncio
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import yaml

from ..config import home

RUNTIMES = [  # name, binary, default OpenAI-compatible base url, model-list path
    ("ollama", "ollama", "http://127.0.0.1:11434", "/api/tags"),
    ("lmstudio", "lms", "http://127.0.0.1:1234", "/v1/models"),
    ("llamacpp", "llama-server", "http://127.0.0.1:8080", "/v1/models"),
    ("vllm", "vllm", "http://127.0.0.1:8000", "/v1/models"),
]
CATALOG = Path(__file__).with_name("catalog.yaml")


def _run(*cmd: str, timeout: float = 3) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _os() -> dict:
    info = {"system": platform.system(), "release": platform.release(), "arch": platform.machine(),
            "name": platform.system(), "immutable": False}
    rel = Path("/etc/os-release")
    if rel.exists():
        kv = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', rel.read_text(), re.M))
        info["name"] = kv.get("PRETTY_NAME") or kv.get("NAME", info["name"])
        info["immutable"] = Path("/run/ostree-booted").exists()
    elif info["system"] == "Darwin":
        info["name"] = f"macOS {platform.mac_ver()[0]}"
    return info


def _cpu() -> dict:
    model, flags = platform.processor() or "", ""
    if Path("/proc/cpuinfo").exists():
        txt = Path("/proc/cpuinfo").read_text()
        m = re.search(r"^model name\s*:\s*(.+)$", txt, re.M)
        model = m.group(1).strip() if m else model
        f = re.search(r"^flags\s*:\s*(.+)$", txt, re.M)
        flags = f.group(1) if f else ""
    elif platform.system() == "Darwin":
        model = _run("sysctl", "-n", "machdep.cpu.brand_string").strip() or model
    return {"model": model, "threads": os.cpu_count() or 1,
            "avx2": " avx2" in f" {flags}", "avx512": " avx512f" in f" {flags}"}


def _memory() -> dict:
    total = avail = None
    if Path("/proc/meminfo").exists():
        kv = dict(re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M))
        total = int(kv.get("MemTotal", 0)) / 1048576
        avail = int(kv.get("MemAvailable", 0)) / 1048576
    elif platform.system() == "Darwin":
        b = _run("sysctl", "-n", "hw.memsize").strip()
        total = int(b) / 1073741824 if b.isdigit() else None
    return {"total_gb": round(total, 1) if total else None, "available_gb": round(avail, 1) if avail else None}


def _gpus(mem_total_gb: float | None) -> list[dict]:
    gpus = []
    out = _run("nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
               "--format=csv,noheader,nounits")
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3 and parts[1].replace(".", "").isdigit():
            gpus.append({"vendor": "nvidia", "name": parts[0], "vram_gb": round(float(parts[1]) / 1024, 1),
                         "used_gb": round(float(parts[2]) / 1024, 1), "driver": parts[3] if len(parts) > 3 else "",
                         "unified": False})
    if not gpus and shutil.which("rocm-smi"):
        out = _run("rocm-smi", "--showproductname", "--showmeminfo", "vram", "--csv")
        names = re.findall(r"Card series,?\s*([^\n,]+)", out) or re.findall(r"card\d+,([^,\n]+)", out)
        sizes = re.findall(r"VRAM Total Memory \(B\),?\s*(\d+)", out) or re.findall(r",(\d{9,})", out)
        for i, size in enumerate(sizes):
            gpus.append({"vendor": "amd", "name": names[i].strip() if i < len(names) else "AMD GPU",
                         "vram_gb": round(int(size) / 1073741824, 1), "used_gb": None, "driver": "", "unified": False})
    if not gpus and platform.system() == "Darwin" and platform.machine() == "arm64":
        chip = _run("sysctl", "-n", "machdep.cpu.brand_string").strip() or "Apple Silicon"
        gpus.append({"vendor": "apple", "name": chip, "vram_gb": mem_total_gb, "used_gb": None,
                     "driver": "Metal", "unified": True})
    return gpus


def _disk() -> dict:
    target = home()
    while not target.exists():
        target = target.parent
    u = shutil.disk_usage(target)
    return {"path": str(target), "free_gb": round(u.free / 1073741824, 1)}


async def _probe_runtime(client: httpx.AsyncClient, name, binary, base, path) -> dict:
    info = {"name": name, "installed": bool(shutil.which(binary)), "running": False,
            "base_url": base + "/v1", "models": []}
    try:
        r = await client.get(base + path)
        r.raise_for_status()
        data = r.json()
        info["running"] = True
        if name == "ollama":
            for m in data.get("models", []):
                d = m.get("details") or {}
                info["models"].append({"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1),
                                       "params": d.get("parameter_size"), "quant": d.get("quantization_level"),
                                       "family": d.get("family")})
        else:
            info["models"] = [{"name": m["id"], "size_gb": None} for m in data.get("data", [])]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return info


async def runtimes() -> list[dict]:
    async with httpx.AsyncClient(timeout=0.8) as c:
        return list(await asyncio.gather(*(_probe_runtime(c, *rt) for rt in RUNTIMES)))


def hardware(key_env: str = "ANTHROPIC_API_KEY") -> dict:
    mem = _memory()
    return {
        "os": _os(), "cpu": _cpu(), "memory": mem, "gpus": _gpus(mem["total_gb"]), "disk": _disk(),
        "tools": {t: bool(shutil.which(t)) for t in ("git", "podman", "docker")},
        "claude": {"key_env": key_env, "key_present": bool(os.environ.get(key_env))},
    }


async def detect(key_env: str = "ANTHROPIC_API_KEY") -> dict:
    info, rts = await asyncio.gather(asyncio.to_thread(hardware, key_env), runtimes())
    info["runtimes"] = rts
    info["recommendations"] = recommend(info)
    return info


# ---------- recommendations ----------

def memory_budget(info: dict) -> dict:
    """How much model fits where. Returns fast (all in GPU / unified) and max (with CPU offload) in GB."""
    ram = info["memory"]["total_gb"] or 8
    avail = info["memory"]["available_gb"] or ram * 0.5
    gpu = max(info["gpus"], key=lambda g: g["vram_gb"] or 0) if info["gpus"] else None
    if gpu and gpu["unified"]:
        fast = ram * 0.65  # macOS lets the GPU wire roughly this much of unified memory
        return {"fast": fast, "max": fast, "where": "unified memory"}
    if gpu and gpu["vram_gb"]:
        fast = gpu["vram_gb"] * 0.9
        return {"fast": fast, "max": fast + avail * 0.6, "where": f"{gpu['name']} ({gpu['vram_gb']} GB)"}
    return {"fast": 0, "max": avail * 0.6, "where": "CPU only"}


def fit(size_gb: float | None, budget: dict) -> str:
    if not size_gb:
        return "unknown"
    need = size_gb + 1.0  # KV cache + runtime overhead at a few-k context
    if need <= budget["fast"]:
        return "fast"
    if need <= budget["max"]:
        return "offload" if budget["fast"] else "cpu"
    return "too_big"


def recommend(info: dict) -> dict:
    catalog = yaml.safe_load(CATALOG.read_text())
    budget = memory_budget(info)
    installed = {m["name"]: m for rt in info["runtimes"] for m in rt["models"]}
    rows = []
    for m in catalog["chat"]:
        inst = installed.get(m["name"])
        rows.append({**m, "installed": bool(inst), "fit": fit((inst or m).get("size_gb") or m["size_gb"], budget)})
    for name, m in installed.items():  # installed models not in the catalog still count
        if name not in {r["name"] for r in rows} and not _is_embed(name):
            rows.append({"name": name, "size_gb": m.get("size_gb"), "params": m.get("params"), "tools": None,
                         "note": "installed", "installed": True, "fit": fit(m.get("size_gb"), budget)})
    order = {"fast": 0, "offload": 1, "cpu": 2, "unknown": 3, "too_big": 4}
    # best = biggest model that runs fast; installed wins ties; tool support required
    candidates = [r for r in rows if r["fit"] == "fast" and r.get("tools") is not False]
    if not candidates:
        candidates = [r for r in rows if r["fit"] in ("offload", "cpu") and r.get("tools") is not False]
    best = max(candidates, key=lambda r: (r["size_gb"] or 0, r["installed"]), default=None)
    have = max((r for r in candidates if r["installed"]), key=lambda r: r["size_gb"] or 0, default=None)
    # ponytail: prefer what's installed unless a download is >1.5x bigger (bigger ~ better for agent work)
    pick = have if have and (have["size_gb"] or 0) * 1.5 >= (best["size_gb"] or 0) else best
    rows.sort(key=lambda r: (order[r["fit"]], -(r["size_gb"] or 0)))
    embed_installed = [n for n in installed if _is_embed(n)]
    return {"budget": budget, "chat": rows, "pick": pick["name"] if pick else None,
            "embed": embed_installed[0] if embed_installed else catalog["embed"][0]["name"],
            "embed_installed": bool(embed_installed), "embed_dim": _embed_dim(catalog, embed_installed)}


def _is_embed(name: str) -> bool:
    return "embed" in name.lower()


def _embed_dim(catalog, installed: list[str]) -> int:
    dims = {e["name"]: e["dim"] for e in catalog["embed"]}
    for n in installed:
        if n in dims or n.split(":")[0] in dims:
            return dims.get(n) or dims[n.split(":")[0]]
    return catalog["embed"][0]["dim"]
