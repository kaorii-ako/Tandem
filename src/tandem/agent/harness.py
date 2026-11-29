"""External agent harnesses (pi, OpenCode) driving the local model on rungs 1-2.

Safety is the same as Tandem's own loop, by construction rather than trust:
- They only ever see the sandbox copy; Tandem verifies the result (schema, `verify`, diff) itself.
- pi in podman (no shell tool) can touch nothing but the mounted sandbox: that is L1, no approval.
- Anything else (on the host, or with a shell tool that can reach the network) is L2: a human approves
  each launch in the approval queue. A rejected launch falls back to Tandem's built-in loop.
- The kill switch stops them (process group kill, container force-removed). Claude is never run through
  a harness, so spend caps stay exact.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .. import approvals, audit, killswitch, tasks
from ..db import new_id

PI_FLAGS = ["-p", "--mode", "json", "--no-session", "--no-extensions", "--no-skills", "--no-prompt-templates",
            "--no-themes", "--no-context-files", "--no-approve", "--offline"]
from .. import resources
from ..system import procs
CONTAINERFILE = resources.path("agent", "pi.Containerfile")


def available(cfg) -> dict:
    """What's installed: {name: {installed, isolated, note}}."""
    podman = bool(shutil.which("podman"))
    image = podman and subprocess.run(["podman", "image", "exists", cfg.harness.pi_image]).returncode == 0
    return {
        "builtin": {"installed": True, "isolated": True, "note": "Tandem's own loop: every tool call checked"},
        "pi": {"installed": bool(shutil.which("pi")) or bool(image), "isolated": bool(image),
               "image": bool(image), "podman": podman,
               "note": "runs in a container that sees only the sandbox" if image else
                       "runs on your machine: each launch needs your approval (build the container to avoid that)"},
        "opencode": {"installed": bool(shutil.which("opencode")), "isolated": False,
                     "note": "runs on your machine: each launch needs your approval"},
    }


def build_pi_image(cfg, job=None, version: str = "latest") -> dict:
    proc = subprocess.Popen(["podman", "build", "-t", cfg.harness.pi_image, "--build-arg", f"PI_VERSION={version}",
                             "-f", str(CONTAINERFILE), str(CONTAINERFILE.parent)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for line in proc.stdout:
        tail = (tail + [line.rstrip()])[-8:]
        if job:
            job.message = line.strip()[:200]
    if proc.wait() != 0:
        raise RuntimeError("podman build failed:\n" + "\n".join(tail))
    return {"image": cfg.harness.pi_image}


def is_isolated(cfg) -> bool:
    h = cfg.harness
    return (h.local == "pi" and h.isolation == "podman" and not h.shell
            and available(cfg)["pi"]["image"])


def _prompt(messages: list[dict]) -> str:
    """Tandem's system + task prompt, flattened for a CLI harness (data blocks preserved)."""
    return "\n\n".join(m["content"] for m in messages if m["role"] in ("system", "user"))


def _pi_config(cfg, model: str, base_url: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="tandem-pi-"))
    (d / "models.json").write_text(json.dumps({"providers": {"tandem": {
        "baseUrl": base_url, "api": "openai-completions", "apiKey": "local",
        "models": [{"id": model, "contextWindow": cfg.local.ctx, "maxTokens": cfg.local.max_tokens}]}}}))
    return d


def _opencode_config(cfg, model: str, base_url: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="tandem-opencode-"))
    perm = {"edit": "allow", "bash": "allow" if cfg.harness.shell else "deny", "webfetch": "deny",
            "external_directory": "deny"}
    (d / "opencode.json").write_text(json.dumps({
        "$schema": "https://opencode.ai/config.json", "autoupdate": False, "share": "disabled", "permission": perm,
        "provider": {"tandem": {"npm": "@ai-sdk/openai-compatible", "name": "Tandem local",
                                "options": {"baseURL": base_url}, "models": {model: {"name": model}}}}}))
    return d / "opencode.json"


def command(cfg, sb, model: str, prompt: str, container: str) -> tuple[list[str], dict, Path | None]:
    """argv, env, temp dir to clean up."""
    h, base = cfg.harness, cfg.local.base_url
    tools = "read,edit,write,grep,find,ls" + (",bash" if h.shell else "")
    if h.local == "pi":
        agent_dir = _pi_config(cfg, model, base)
        pi_args = PI_FLAGS + ["--provider", "tandem", "--model", model, "--tools", tools,
                              "--thinking", "medium" if cfg.local.thinking else "off", "--", prompt]
        if is_isolated(cfg):
            workdir = f"/work/{sb.rel}" if sb.rel else "/work"
            argv = ["podman", "run", "--rm", "--name", container, "--network=host", "--userns=keep-id",
                    "--pids-limit=512", "--memory=4g", "-v", f"{sb.top}:/work:Z", "-v", f"{agent_dir}:/pi:Z",
                    "-e", "PI_CODING_AGENT_DIR=/pi", "-w", workdir, h.pi_image, "pi", *pi_args]
            return argv, _clean_env(), agent_dir
        env = {**_clean_env(), "PI_CODING_AGENT_DIR": str(agent_dir), "PI_OFFLINE": "1", "PI_TELEMETRY": "0"}
        return [shutil.which("pi") or "pi", *pi_args], env, agent_dir
    if h.local == "opencode":
        conf = _opencode_config(cfg, model, base)
        env = {**_clean_env(), "OPENCODE_CONFIG": str(conf)}
        argv = [shutil.which("opencode") or "opencode", "run", "--format", "json", "-m", f"tandem/{model}",
                "--dir", str(sb.root), prompt]
        return argv, env, conf.parent
    raise ValueError(f"unknown harness {h.local}")


def _clean_env() -> dict:
    """Host-mode harnesses get no cloud credentials or tokens: they only talk to the local model."""
    from ..vault import scrubbed_env
    return scrubbed_env()


def parse_output(name: str, out: str) -> tuple[str, int, list[dict]]:
    """(final text, tool calls, compact event log) from a harness's JSON lines."""
    final, calls, log = "", 0, []
    for line in out.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = e.get("type")
        if name == "pi":
            if t == "tool_execution_start":
                calls += 1
                log.append({"tool": e.get("toolName"), "args": e.get("args")})
            elif t == "message_end" and (e.get("message") or {}).get("role") == "assistant":
                text = "".join(c.get("text", "") for c in e["message"].get("content", []) if c.get("type") == "text")
                if text.strip():
                    final = text
        elif name == "opencode":
            part = e.get("part") or {}
            if t == "tool_use" or part.get("type") == "tool":
                calls += 1
                log.append({"tool": part.get("tool"), "args": (part.get("state") or {}).get("input")})
            elif t == "text" and part.get("text"):
                final = part["text"]
    return final.strip(), calls, log


async def run(ctx, task: dict, route, rid: str, sb, messages: list[dict]) -> dict | None:
    """Run the configured harness for one attempt. Returns None if a human declined the launch
    (the caller then uses Tandem's own loop), else {exit, final, calls, log}."""
    cfg = ctx.cfg
    container = f"tandem-{cfg.harness.local}-{new_id()}"
    argv, env, tmp = command(cfg, sb, route.model, _prompt(messages), container)
    isolated = is_isolated(cfg)
    shown = [a if len(a) < 300 else a[:300] + "..." for a in argv]
    audit.log(ctx.conn, f"agent:{rid}", "harness_launch", {"harness": cfg.harness.local, "isolated": isolated,
                                                             "argv": shown}, task_id=task["id"], run_id=rid)
    if not isolated:
        aid = approvals.request(ctx.conn, rid, task["id"], f"harness_{cfg.harness.local}",
                                {"command": shown, "cwd": str(sb.root), "isolation": "none (runs on your machine)",
                                 "shell_tool": cfg.harness.shell}, "external",
                                "Run an external agent harness against the sandbox copy.")
        tasks.set_status(ctx.conn, task["id"], "waiting_approval")
        status, _ = await approvals.wait(ctx.conn, aid, cfg.limits.approval_timeout_s)
        tasks.set_status(ctx.conn, task["id"], "running")
        if status != "approved":
            procs.rmtree(tmp, ignore_errors=True)
            return None
    killswitch.check()
    proc = await asyncio.create_subprocess_exec(*argv, cwd=sb.root, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                **procs.spawn_kwargs())
    try:
        out, err = await asyncio.wait_for(proc.communicate(), cfg.harness.timeout_s)
        code = proc.returncode
    except (asyncio.TimeoutError, asyncio.CancelledError) as e:
        await procs.kill_tree_async(proc.pid)
        try:
            proc.kill()  # if taskkill failed, the direct child still goes, so the cancel can finish
        except ProcessLookupError:
            pass
        await proc.wait()
        if argv[0] == "podman":
            await asyncio.to_thread(subprocess.run, ["podman", "rm", "-f", "-t", "0", container], capture_output=True)
        procs.rmtree(tmp, ignore_errors=True)
        if isinstance(e, asyncio.CancelledError):
            raise
        return {"exit": 124, "final": "", "calls": 0, "log": [], "stderr": f"timed out after {cfg.harness.timeout_s:.0f}s"}
    procs.rmtree(tmp, ignore_errors=True)
    final, calls, log = parse_output(cfg.harness.local, out.decode(errors="replace"))
    audit.log(ctx.conn, f"agent:{rid}", "harness_done", {"exit": code, "tool_calls": calls, "final": final[:300]},
              task_id=task["id"], run_id=rid)
    return {"exit": code, "final": final, "calls": calls, "log": log[-50:],
            "stderr": err.decode(errors="replace")[-2000:]}
