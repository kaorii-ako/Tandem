"""Every local model server Tandem knows how to find. All speak the OpenAI chat API; detection only
differs in default port, binary name and how to tell servers on the same port apart."""
from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    port: int
    binaries: tuple[str, ...] = ()
    v1: str = "/v1"                 # OpenAI-compatible prefix
    models_path: str = "/v1/models"
    fingerprint: str | None = None  # path only this server answers (disambiguates shared ports)
    url: str = ""                   # where to get it
    managed: bool = False           # Tandem can install and run it itself

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def base_url(self) -> str:
        return self.base + self.v1


PROVIDERS = [
    Provider("llamacpp", "llama.cpp", 8080, ("llama-server",), fingerprint="/props",
             url="https://github.com/ggml-org/llama.cpp", managed=True),
    Provider("ollama", "Ollama", 11434, ("ollama",), models_path="/api/tags", url="https://ollama.com"),
    Provider("lmstudio", "LM Studio", 1234, ("lms",), url="https://lmstudio.ai"),
    Provider("vllm", "vLLM", 8000, ("vllm",), fingerprint="/version", url="https://docs.vllm.ai"),
    Provider("sglang", "SGLang", 30000, ("sglang",), fingerprint="/get_model_info", url="https://github.com/sgl-project/sglang"),
    Provider("localai", "LocalAI", 8080, ("local-ai", "localai"), fingerprint="/readyz", url="https://localai.io"),
    Provider("llamafile", "llamafile", 8080, ("llamafile",), fingerprint="/props", url="https://github.com/Mozilla-Ocho/llamafile"),
    Provider("mlx", "MLX LM", 8080, ("mlx_lm.server",), url="https://github.com/ml-explore/mlx-lm"),
    Provider("koboldcpp", "KoboldCpp", 5001, ("koboldcpp",), fingerprint="/api/v1/model", url="https://github.com/LostRuins/koboldcpp"),
    Provider("textgen", "text-generation-webui", 5000, (), fingerprint="/v1/internal/model/info",
             url="https://github.com/oobabooga/text-generation-webui"),
    Provider("tabbyapi", "TabbyAPI", 5000, (), fingerprint="/v1/model", url="https://github.com/theroyallab/tabbyAPI"),
    Provider("jan", "Jan", 1337, ("jan",), url="https://jan.ai"),
    Provider("gpt4all", "GPT4All", 4891, ("gpt4all",), url="https://gpt4all.io"),
    Provider("lemonade", "Lemonade", 8000, ("lemonade-server",), v1="/api/v1", models_path="/api/v1/models",
             url="https://lemonade-server.ai"),
]
BY_NAME = {p.name: p for p in PROVIDERS}


async def _get(c: httpx.AsyncClient, url: str):
    try:
        r = await c.get(url)
        return r if r.status_code < 400 else None
    except httpx.HTTPError:
        return None


def _models(p: Provider, data) -> list[dict]:
    if p.name == "ollama":
        out = []
        for m in data.get("models", []):
            d = m.get("details") or {}
            out.append({"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1),
                        "params": d.get("parameter_size"), "quant": d.get("quantization_level")})
        return out
    return [{"name": m.get("id") or m.get("name"), "size_gb": None} for m in data.get("data", data.get("models", []))
            if isinstance(m, dict)]


async def detect(timeout: float = 0.8) -> list[dict]:
    """One probe per port, then fingerprints to tell same-port servers apart."""
    async with httpx.AsyncClient(timeout=timeout) as c:
        ports = sorted({p.port for p in PROVIDERS})
        alive = dict(zip(ports, await asyncio.gather(*(_get(c, f"http://127.0.0.1:{port}/v1/models") for port in ports))))
        ollama = await _get(c, "http://127.0.0.1:11434/api/tags")
        lemonade = await _get(c, "http://127.0.0.1:8000/api/v1/models")
        out = []
        claimed: set[int] = set()
        for p in PROVIDERS:
            info = {"name": p.name, "label": p.label, "installed": any(shutil.which(b) for b in p.binaries),
                    "running": False, "base_url": p.base_url, "models": [], "url": p.url, "managed": p.managed}
            resp = ollama if p.name == "ollama" else lemonade if p.name == "lemonade" else alive.get(p.port)
            if resp is not None and p.port not in claimed:
                same_port = [q for q in PROVIDERS if q.port == p.port and q.name not in ("ollama", "lemonade")]
                is_it = True
                if len(same_port) > 1 and p.fingerprint:
                    is_it = await _get(c, p.base + p.fingerprint) is not None
                elif len(same_port) > 1:  # no fingerprint: only if no fingerprinted sibling answered
                    for q in same_port:
                        if q.fingerprint and await _get(c, q.base + q.fingerprint) is not None:
                            is_it = False
                if is_it:
                    try:
                        info["models"] = _models(p, resp.json())
                        info["running"] = True
                        claimed.add(p.port)
                    except ValueError:
                        pass
            out.append(info)
        return out
