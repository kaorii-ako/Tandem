import asyncio
import shutil
import subprocess

import pytest

from evals.harness import make_cfg
from tandem import sandbox
from tandem.tools.builtin import default_registry
from tandem.tools.registry import Env

IMAGE = "docker.io/library/debian:13"


def have_image():
    return shutil.which("podman") and subprocess.run(["podman", "image", "exists", IMAGE]).returncode == 0


@pytest.mark.skipif(not have_image(), reason="podman or local test image not available")
def test_shell_runs_in_networkless_container_and_writes_to_sandbox(tmp_path):
    cfg = make_cfg(tmp_path, {})
    cfg.sandbox.image = IMAGE
    sb = sandbox.create("pod", None)
    reg = default_registry(cfg)
    assert reg.tools["shell"].tier == "sandbox_write"
    env = Env(cfg, None, {"id": "t"}, "r", sb)
    out = asyncio.run(reg.tools["shell"].fn(env, {"command": "echo hi > made.txt && cat /etc/os-release | head -1 && "
                                                              "(getent hosts example.com || echo NO-NETWORK)"}))
    assert "exit code 0" in out and "NO-NETWORK" in out
    assert (sb.root / "made.txt").read_text().strip() == "hi"
    assert "made.txt" in sb.diff()
    left = subprocess.run(["podman", "ps", "-a", "--filter", "name=tandem-", "-q"], capture_output=True, text=True)
    assert left.stdout.strip() == ""  # no stray containers
