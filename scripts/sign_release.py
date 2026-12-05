"""Write latest.json for a release and sign it and every artifact with the update key.

    TANDEM_UPDATE_SIGNING_KEY=<base64 raw ed25519 key> python scripts/sign_release.py dist v1.1.0 [notes.md]

Fails (exit 1) when the key is missing or doesn't match the public key the app ships with, so a release can
never go out that installed copies would refuse.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

UPDATER = (Path(__file__).resolve().parents[1] / "src/tandem/system/updater.py").read_text()
PUBLIC_KEY = re.search(r'^PUBLIC_KEY = "([0-9a-f]{64})"', UPDATER, re.M)[1]
ASSET_PREFIX = "https://github.com/kaorii-ako/Tandem/releases/download/"

KINDS = {"appimage": "-x86_64.AppImage", "flatpak": ".flatpak", "windows": "-windows-x64-setup.exe"}
MIN_VERSION = "1.0.0"  # the first version with the updater; older ones need a manual download


def main(dist: Path, tag: str, notes: str = "", public_key: str = PUBLIC_KEY, url: str = "") -> int:
    """url: where the files will be served (default: the GitHub release for tag); tests pass their own."""
    raw = os.environ.get("TANDEM_UPDATE_SIGNING_KEY", "").strip()
    if not raw:
        print("TANDEM_UPDATE_SIGNING_KEY is not set; refusing to publish an unsigned release")
        return 1
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    if pub != public_key:
        print("the signing key doesn't match PUBLIC_KEY in src/tandem/system/updater.py")
        return 1
    version = tag.lstrip("v")
    assets = {}
    for k, suffix in KINDS.items():
        found = sorted(dist.glob(f"Tandem-*{suffix}"))
        if not found:
            continue
        f = found[0]
        data = f.read_bytes()
        sig = base64.b64encode(key.sign(data))
        f.with_name(f.name + ".sig").write_bytes(sig + b"\n")
        assets[k] = {"url": f"{url or ASSET_PREFIX + tag}/{f.name}", "size": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(), "signature": sig.decode()}
    if not assets:
        print(f"no release files in {dist}")
        return 1
    manifest = json.dumps({"version": version, "tag": tag, "notes": notes[:4000], "min_version": MIN_VERSION,
                           "assets": assets}, indent=1).encode()
    (dist / "latest.json").write_bytes(manifest)
    (dist / "latest.json.sig").write_bytes(base64.b64encode(key.sign(manifest)) + b"\n")
    print(f"signed {', '.join(assets)} and latest.json for {version}")
    return 0


if __name__ == "__main__":
    notes = Path(sys.argv[3]).read_text() if len(sys.argv) > 3 else ""
    sys.exit(main(Path(sys.argv[1]), sys.argv[2], notes))
