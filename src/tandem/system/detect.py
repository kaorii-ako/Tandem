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

from .. import resources
CATALOG = resources.path("system", "catalog.yaml")


def _run(*cmd: str, timeout: float = 3) -> str:
    try:
        argv = list(cmd)
        if os.environ.get("FLATPAK_ID"):
            flatpak_spawn = shutil.which("flatpak-spawn")
            if not flatpak_spawn:
                return ""
            argv = [flatpak_spawn, "--host", *cmd]
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _has_command(name: str) -> bool:
    if os.environ.get("FLATPAK_ID"):
        return bool(_run("sh", "-c", 'command -v "$1"', "sh", name).strip())
    return shutil.which(name) is not None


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
    elif platform.system() == "Windows":
        from .procs import windows_memory
        total, avail = windows_memory() or (None, None)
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
    if not gpus and _has_command("rocm-smi"):
        out = _run("rocm-smi", "--showproductname", "--showmeminfo", "vram", "--csv")
        names = re.findall(r"Card series,?\s*([^\n,]+)", out) or re.findall(r"card\d+,([^,\n]+)", out)
        sizes = re.findall(r"VRAM Total Memory \(B\),?\s*(\d+)", out) or re.findall(r",(\d{9,})", out)
        for i, size in enumerate(sizes):
            gpus.append({"vendor": "amd", "name": names[i].strip() if i < len(names) else "AMD GPU",
                         "vram_gb": round(int(size) / 1073741824, 1), "used_gb": None, "driver": "", "unified": False})
    if not gpus and platform.system() == "Linux":
        gpus = _sysfs_gpus()
    if not gpus and platform.system() == "Darwin" and platform.machine() == "arm64":
        chip = _run("sysctl", "-n", "machdep.cpu.brand_string").strip() or "Apple Silicon"
        gpus.append({"vendor": "apple", "name": chip, "vram_gb": mem_total_gb, "used_gb": None,
                     "driver": "Metal", "unified": True})
    return gpus


def _sysfs_gpus(drm: Path = Path("/sys/class/drm")) -> list[dict]:
    """AMD/Intel cards via the kernel driver (no rocm-smi needed). Skips iGPUs' small carve-outs."""
    vendors = {"0x1002": "amd", "0x8086": "intel"}
    gpus = []
    for dev in sorted(drm.glob("card[0-9]*/device")):
        try:
            vendor = vendors.get((dev / "vendor").read_text().strip())
            total = int((dev / "mem_info_vram_total").read_text())
            used = int((dev / "mem_info_vram_used").read_text())
        except (OSError, ValueError):
            continue
        if not vendor or total < 2 * 1073741824:
            continue
        slot = dev.resolve().name
        m = re.findall(r'"([^"]*)"', _run("lspci", "-mm", "-s", slot))
        name = m[2] if len(m) > 2 else f"{vendor.upper()} GPU"
        gpus.append({"vendor": vendor, "name": name, "vram_gb": round(total / 1073741824, 1),
                     "used_gb": round(used / 1073741824, 1), "driver": "", "unified": False})
    return gpus


def _disk() -> dict:
    target = home()
    while not target.exists():
        target = target.parent
    u = shutil.disk_usage(target)
    return {"path": str(target), "free_gb": round(u.free / 1073741824, 1)}


async def runtimes() -> list[dict]:
    from .providers import detect as detect_providers
    return await detect_providers()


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
    """GB of model that fits: `fast` entirely in GPU/unified memory, `ram` extra in system RAM."""
    ram = info["memory"]["total_gb"] or 8
    gpu = max(info["gpus"], key=lambda g: g["vram_gb"] or 0) if info["gpus"] else None
    if gpu and gpu["unified"]:
        fast = ram * 0.65  # macOS lets the GPU wire roughly this much of unified memory
        return {"fast": fast, "ram": 0.0, "max": fast, "where": f"{gpu['name']} unified memory"}
    ram_budget = ram * 0.7  # leave room for the OS and your apps
    if gpu and gpu["vram_gb"]:
        fast = gpu["vram_gb"] * 0.9
        return {"fast": fast, "ram": ram_budget, "max": fast + ram_budget,
                "where": f"{gpu['name']} ({gpu['vram_gb']} GB) + {ram:.0f} GB RAM"}
    return {"fast": 0.0, "ram": ram_budget, "max": ram_budget, "where": f"CPU with {ram:.0f} GB RAM"}


def fit(size_gb: float | None, budget: dict, moe: bool = False) -> str:
    """fast: all on GPU | moe: MoE with experts in RAM (still quick) | offload: dense, split (slow) |
    cpu: no GPU | too_big"""
    if not size_gb:
        return "unknown"
    need = size_gb + 1.0  # KV cache + runtime overhead
    if need <= budget["fast"]:
        return "fast"
    if need <= budget["max"]:
        if not budget["fast"]:
            return "cpu"
        return "moe" if moe else "offload"
    return "too_big"


def _installed_names(info: dict) -> dict[str, list[str]]:
    """catalog name -> where it's installed (managed llama.cpp file, Ollama hf.co tag, or a server's list)."""
    from . import llamacpp
    files = {m["file"] for m in llamacpp.installed_models()}
    served = {m["name"] for rt in info.get("runtimes", []) for m in rt["models"]}
    out: dict[str, list[str]] = {}
    for e in yaml.safe_load(CATALOG.read_text())["chat"]:
        where = []
        if e["file"] in files:
            where.append("managed")
        if f"hf.co/{e['repo']}:{e['quant']}" in served or e["name"] in served:
            where.append("server")
        if where:
            out[e["name"]] = where
    return out


def recommend(info: dict) -> dict:
    catalog = yaml.safe_load(CATALOG.read_text())
    budget = memory_budget(info)
    have = _installed_names(info)
    rows = []
    for m in catalog["chat"]:
        f = fit(m["size_gb"], budget, m.get("moe", False))
        rows.append({**m, "tools": True, "installed": m["name"] in have, "installed_via": have.get(m["name"], []),
                     "ollama_name": f"hf.co/{m['repo']}:{m['quant']}", "fit": f})
    known = {r["name"] for r in rows} | {r["ollama_name"] for r in rows}
    for rt in info.get("runtimes", []):  # whatever else the running servers already have
        for m in rt["models"]:
            if m["name"] not in known and not _is_embed(m["name"]):
                rows.append({"name": m["name"], "size_gb": m.get("size_gb"), "params": m.get("params"), "rank": 0,
                             "note": f"on {rt['label']}", "installed": True, "installed_via": ["server"],
                             "fit": fit(m.get("size_gb"), budget), "server": rt["name"]})
                known.add(m["name"])
    good = [r for r in rows if r["fit"] in ("fast", "moe") and r.get("rank")]
    if not good:
        good = [r for r in rows if r["fit"] in ("offload", "cpu") and r.get("rank")]
    if not budget["fast"]:
        cpu_picks = [r for r in good if r.get("cpu_preferred")]
        if cpu_picks:
            good = cpu_picks
    best = max(good, key=lambda r: r["rank"], default=None)
    have_best = max((r for r in good if r["installed"]), key=lambda r: r["rank"], default=None)
    # ponytail: an installed model wins if it's within 6 rank points of the best download
    pick = have_best if have_best and best and have_best["rank"] >= best["rank"] - 6 else best
    order = {"fast": 0, "moe": 1, "offload": 2, "cpu": 3, "unknown": 4, "too_big": 5}
    rows.sort(key=lambda r: (order[r["fit"]], -(r.get("rank") or 0)))
    embed = catalog["embed"][0]
    served_embeds = [m["name"] for rt in info.get("runtimes", []) for m in rt["models"] if _is_embed(m["name"])]
    from . import llamacpp
    embed_file = any(m["file"] == embed["file"] for m in llamacpp.installed_models())
    return {"budget": budget, "chat": rows, "pick": pick["name"] if pick else None,
            "embed": embed["name"], "embed_entry": embed, "embed_installed": embed_file or bool(served_embeds),
            "embed_served": served_embeds[0] if served_embeds else None, "embed_dim": embed["dim"]}


def _is_embed(name: str) -> bool:
    return "embed" in name.lower()
