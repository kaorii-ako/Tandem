"""Files that ship with Tandem (web pages, the schema, the model catalog, prompts), found the same way whether
Tandem runs from source, from a wheel, or frozen by PyInstaller (where they live under sys._MEIPASS)."""
from __future__ import annotations

import sys
from pathlib import Path


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def base() -> Path:
    if frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "tandem"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def path(*parts: str) -> Path:
    """resources.path("web", "static") -> the bundled folder."""
    return base().joinpath(*parts)


def version() -> str:
    try:
        from importlib.metadata import version as v
        return v("tandem")
    except Exception:  # frozen without metadata, or an uninstalled checkout
        p = base().parent.parent / "pyproject.toml"
        if p.exists():
            import re
            m = re.search(r'^version\s*=\s*"([^"]+)"', p.read_text(), re.M)
            if m:
                return m.group(1)
        return "0"
