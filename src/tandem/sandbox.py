"""Reversible workspaces. Agents only ever write inside a sandbox; a human applies or discards the diff.

- scope is (inside) a git repo -> `git worktree` of HEAD plus a snapshot of uncommitted changes
- scope is a plain folder      -> a copy, turned into a throwaway git repo for diffing
- no scope                     -> an empty throwaway repo
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import home

GIT = ["git", "-c", "user.name=Tandem", "-c", "user.email=tandem@localhost", "-c", "commit.gpgsign=false"]
COPY_IGNORE = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "target", "dist")
# what running code or tests leaves behind; never part of a change to review, even in repos without a .gitignore
BUILD_LEFTOVERS = [f":(exclude,glob){g}" for g in ("**/__pycache__/**", "**/*.pyc", "**/.pytest_cache/**",
                                                     "**/.mypy_cache/**", "**/.ruff_cache/**")]


class SandboxError(Exception):
    pass


def git(cwd, *args, input: str | None = None, check: bool = True, git_dir: str | None = None) -> str:
    # git_dir: the sandbox's repo, kept outside the folder containers mount, so nothing an agent writes there
    # (hooks, core.fsmonitor, a rewritten .git file) can make the host's git run code
    env = {**os.environ, "GIT_DIR": git_dir, "GIT_WORK_TREE": str(cwd)} if git_dir else None
    r = subprocess.run([*GIT, *args], cwd=cwd, capture_output=True, text=True, input=input, env=env)
    if check and r.returncode != 0:
        raise SandboxError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:500]}")
    return r.stdout


@dataclass
class Sandbox:
    kind: str           # worktree | copy | empty
    top: str            # sandbox repo top level
    rel: str            # scope path relative to top ("" = whole repo)
    source_top: str | None  # where `apply` writes: the user's repo top level or plain folder
    base: str           # commit the diff is taken against
    git_dir: str | None = None  # outside `top`; None only for sandboxes made before 1.1

    @property
    def root(self) -> Path:
        return Path(self.top) / self.rel if self.rel else Path(self.top)

    def ref(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_ref(cls, ref: str) -> "Sandbox":
        return cls(**json.loads(ref))

    def resolve(self, rel_path: str) -> Path:
        """Map an agent-supplied path into the sandbox; refuse anything that escapes it."""
        p = (self.root / rel_path.lstrip("/")).resolve()
        root = self.root.resolve()
        if p != root and root not in p.parents:
            raise PermissionError(f"path escapes the sandbox: {rel_path}")
        if ".git" in p.relative_to(root).parts:
            raise PermissionError("the sandbox's .git directory is off limits")
        return p

    def reset(self) -> None:
        git(self.top, "reset", "-q", "--hard", self.base, git_dir=self.git_dir)
        git(self.top, "clean", "-q", "-fd", git_dir=self.git_dir)

    def diff(self) -> str:
        git(self.top, "add", "-A", git_dir=self.git_dir)
        args = ["diff", "--cached", "--binary", self.base, "--", self.rel or ".", *BUILD_LEFTOVERS]
        return git(self.top, *args, git_dir=self.git_dir)

    def remove(self) -> None:
        if self.kind == "worktree" and self.source_top:
            git(self.source_top, "worktree", "remove", "--force", self.top, check=False)
            git(self.source_top, "worktree", "prune", check=False)
        if Path(self.top).exists():
            _rmtree(self.top, ignore_errors=True)
        if self.git_dir and self.kind != "worktree" and Path(self.git_dir).exists():
            _rmtree(self.git_dir, ignore_errors=True)


def _snapshot(top, msg: str, git_dir: str | None = None) -> str:
    git(top, "add", "-A", git_dir=git_dir)
    git(top, "commit", "-q", "--allow-empty", "--no-verify", "-m", msg, git_dir=git_dir)
    return git(top, "rev-parse", "HEAD", git_dir=git_dir).strip()


def _own_repo(dest: Path) -> str:
    """A fresh repo for dest whose .git lives next to it, not inside it."""
    gd = dest.with_name(dest.name + ".git")
    if gd.exists():
        _rmtree(gd)
    git(dest, "init", "-q", "--separate-git-dir", str(gd))
    (dest / ".git").unlink()
    return str(gd)


def create(task_id: str, scope_dir: str | None) -> Sandbox:
    if not shutil.which("git"):  # every sandbox (worktree or copy) tracks changes with git
        raise SandboxError("Tandem needs Git to keep an agent's changes reviewable. Install Git "
                           "(on Windows: Git for Windows, git-scm.com), then try again.")
    dest = home() / "sandboxes" / task_id
    if dest.exists():
        _rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not scope_dir:
        dest.mkdir()
        gd = _own_repo(dest)
        return Sandbox("empty", str(dest), "", None, _snapshot(dest, "tandem: empty", gd), gd)
    src = Path(scope_dir)
    if not src.is_dir():
        raise SandboxError(f"scope is not a folder: {scope_dir}")
    top = git(src, "rev-parse", "--show-toplevel", check=False).strip()
    if top:
        rel = str(src.resolve().relative_to(Path(top).resolve()))
        rel = "" if rel == "." else rel
        git(top, "worktree", "add", "-q", "--detach", str(dest), "HEAD")
        gd = git(dest, "rev-parse", "--absolute-git-dir").strip()  # in the user's repo, outside dest
        # carry over uncommitted work so the agent sees what the user sees
        patch = git(top, "diff", "--binary", "HEAD")
        if patch.strip():
            git(dest, "apply", "--whitespace=nowarn", input=patch, git_dir=gd)
        for f in git(top, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
            if f:
                (dest / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(top) / f, dest / f, follow_symlinks=False)
        return Sandbox("worktree", str(dest), rel, top, _snapshot(dest, "tandem: snapshot", gd), gd)
    # ponytail: plain-folder copy has no size limit; add one if people scope huge non-git folders
    shutil.copytree(src, dest, symlinks=True, ignore=COPY_IGNORE)
    gd = _own_repo(dest)
    return Sandbox("copy", str(dest), "", str(src.resolve()), _snapshot(dest, "tandem: snapshot", gd), gd)


def apply(sb: Sandbox, diff: str) -> None:
    """Human-initiated: write the reviewed diff into the real folder."""
    if not diff.strip():
        return
    if not sb.source_top:
        raise SandboxError("this task had no folder; there is nothing to apply the diff to")
    git(sb.source_top, "apply", "--check", "--whitespace=nowarn", input=diff)
    git(sb.source_top, "apply", "--whitespace=nowarn", input=diff)


from .system.procs import WINDOWS, kill_tree_async, shell_argv, spawn_kwargs  # noqa: E402  (re-exported: shell_argv)
from .system.procs import rmtree as _rmtree  # noqa: E402


async def run_cmd(argv: list[str], cwd: Path, timeout: float, max_chars: int = 20000) -> tuple[int, str]:
    """Run a command; kill it on timeout or cancellation (kill switch)."""
    from .vault import scrubbed_env  # host commands never see Tandem's tokens or API keys
    if WINDOWS and argv[:4] == ["cmd.exe", "/d", "/s", "/c"]:
        # a list would be re-quoted with backslashes, which cmd.exe doesn't understand; the shell form wraps the
        # command line in one pair of quotes that cmd strips again, so the user's own quotes survive intact
        proc = await asyncio.create_subprocess_shell(argv[4], cwd=cwd, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.STDOUT, env=scrubbed_env(),
                                                     **spawn_kwargs())
    else:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=cwd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, env=scrubbed_env(),
                                                    **spawn_kwargs())
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as e:
        await kill_tree_async(proc.pid)  # the whole group: a test runner's children too
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        if isinstance(e, asyncio.CancelledError):
            raise
        return 124, f"timed out after {timeout:.0f}s"
    text = out.decode(errors="replace")
    if len(text) > max_chars:
        text = text[:max_chars // 2] + "\n...[truncated]...\n" + text[-max_chars // 2:]
    return proc.returncode, text


def podman_argv(sb: Sandbox, image: str, command: str, name: str) -> list[str]:
    return ["podman", "run", "--rm", "--name", name, "--network=none", "--pids-limit=256", "--memory=2g",
            "-v", f"{sb.top}:/work:Z", "-w", f"/work/{sb.rel}" if sb.rel else "/work",
            image, "sh", "-c", command]
