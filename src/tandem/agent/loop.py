"""Task orchestration (the ladder) and the per-attempt agent loop."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

import jsonschema

from .. import audit, killswitch, permissions, router, sandbox as sandbox_mod, tasks
from ..db import dumps, new_id, now, tx
from ..models.cost import BudgetExceeded
from ..models.gateway import Gateway, PinnedLocal, Unavailable
from . import prompts

FINISH = {"name": "finish", "description": "Call when the task is complete.",
          "parameters": {"type": "object", "properties": {"summary": {"type": "string"}},
                         "required": ["summary"], "additionalProperties": False}}


@dataclass
class Ctx:
    cfg: object
    conn: object
    gw: Gateway
    tools: object = None  # tools.registry.Registry; defaults to the built-ins
    memory: object = None  # memory.store.Memory (M5)

    def __post_init__(self):
        if self.tools is None:
            from ..tools.builtin import default_registry
            self.tools = default_registry(self.cfg)
        if self.memory is None:
            from ..memory.store import Memory
            self.memory = Memory(self.conn, self.gw)


@dataclass
class Outcome:
    ok: bool
    run_id: str
    signal: str | None = None
    detail: str = ""
    final: str = ""
    diff: str = ""
    transcript: list = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"final answer: {self.final[:2000]}"] if self.final else []
        for m in self.transcript[-12:]:
            if m["role"] == "assistant":
                calls = ", ".join(f"{c['name']}({json.dumps(c['args'])[:200]})" for c in m.get("tool_calls") or [])
                lines.append(f"assistant: {m.get('content', '')[:500]} {calls}".strip())
            elif m["role"] == "tool":
                lines.append(f"tool result: {m['content'][:300]}")
        if self.diff:
            lines.append("diff:\n" + self.diff[:6000])
        return "\n".join(lines)


# ---------- runs + messages ----------

def start_run(ctx: Ctx, task: dict, route, role: str = "worker") -> str:
    rid = new_id()
    ctx.conn.execute("INSERT INTO runs (id,task_id,attempt,provider,model,role,route_reason,started_at)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (rid, task["id"], route.rung, route.provider, route.model, role, route.reason, now()))
    return rid


def end_run(ctx: Ctx, rid: str, status: str, signal: str | None = None, detail: str = "", diff: str = "") -> None:
    ctx.conn.execute("UPDATE runs SET status=?, fail_signal=?, fail_detail=?, diff=?, ended_at=? WHERE id=?",
                     (status, signal, detail[:2000], diff, now(), rid))


def record(ctx: Ctx, rid: str, msg: dict, trusted: bool, comp=None) -> None:
    with tx(ctx.conn):
        seq = ctx.conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM messages WHERE run_id=?", (rid,)).fetchone()[0]
        c = comp.cost_usd if comp else 0.0
        ctx.conn.execute("INSERT INTO messages (run_id,seq,role,content,trusted,tokens_in,tokens_out,cost_usd,created_at)"
                         " VALUES (?,?,?,?,?,?,?,?,?)",
                         (rid, seq, msg["role"], dumps({k: v for k, v in msg.items() if k != "role"}), int(trusted),
                          comp.tokens_in if comp else None, comp.tokens_out if comp else None, c, now()))
        if comp:
            ctx.conn.execute("UPDATE runs SET cost_usd=cost_usd+?, steps=steps+1 WHERE id=?", (c, rid))


def parse_json(text: str):
    t = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in answer")
    return json.loads(t[start:end + 1])


# ---------- one attempt ----------

async def attempt(ctx: Ctx, task: dict, route, prior: Outcome | None, sb) -> Outcome:
    from ..models.local import ContextLimitExceeded
    from ..tools.registry import Env, SchemaInvalid
    rid = start_run(ctx, task, route)
    ctx.conn.execute("UPDATE runs SET sandbox_ref=? WHERE id=?", (sb.ref(), rid))
    audit.log(ctx.conn, "router", "route", {"rung": route.rung, "provider": route.provider, "model": route.model,
                                            "reason": route.reason}, task_id=task["id"], run_id=rid)
    level = permissions.level_for(ctx.cfg, task)
    from ..auth import owner_of
    procedures = ctx.memory.procedures(include_private=route.provider not in ("claude", "claude_code"),
                                       space_id=task.get("space_id"), owner=owner_of(task)) if ctx.memory else []
    messages = prompts.build(task, level, route.rung, prior, procedures)
    for m in messages:
        record(ctx, rid, m, trusted=True)
    offered = ctx.tools.offered(ctx.cfg, task)
    tools = [t.spec() for t in offered] + [FINISH]
    env = Env(ctx.cfg, ctx.conn, task, rid, sb, extra={"gw": ctx.gw, "memory": ctx.memory,
                                                                    "provider": route.provider})
    max_steps = task.get("max_steps") or ctx.cfg.limits.max_steps
    out = Outcome(ok=False, run_id=rid, transcript=messages)

    def fail(signal, detail=""):
        out.signal, out.detail = signal, detail
        try:
            out.diff = sb.diff()
        except sandbox_mod.SandboxError:
            pass
        end_run(ctx, rid, "stuck" if signal == "loop_detected" else "failed", signal, detail, out.diff)
        return out

    try:
        # external harnesses run with this machine owner's rights (on the host they need an approval the task's
        # owner gives): only for the owner's own tasks
        if (route.provider == "local" and ctx.cfg.harness.local != "builtin" and level == "L1"
                and task.get("owner_admin", True)):
            done = await _harness(ctx, task, route, rid, messages, out, fail, sb)
            if done is not None:
                return done
        return await _steps(ctx, task, route, rid, messages, tools, max_steps, out, fail, env, sb, SchemaInvalid)
    except Unavailable as e:
        end_run(ctx, rid, "failed", "local_unavailable" if route.provider == "local" else "provider_unavailable", str(e))
        raise
    except ContextLimitExceeded as e:
        return fail("context_limit", str(e))
    except BudgetExceeded as e:
        end_run(ctx, rid, "failed", "budget", str(e))
        raise


async def _steps(ctx, task, route, rid, messages, tools, max_steps, out, fail, env, sb, SchemaInvalid) -> Outcome:
    from .stuck import StuckDetector
    stuck = StuckDetector()
    final = None
    for _ in range(max_steps):
        comp = await ctx.gw.complete(route.provider, route.model, messages, tools, task=task, run_id=rid,
                                     strict=route.rung == 2)
        msg = {"role": "assistant", "content": comp.text,
               "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in comp.tool_calls]}
        if comp.raw:
            msg["raw"] = comp.raw
        messages.append(msg)
        record(ctx, rid, msg, trusted=False, comp=comp)
        if comp.refusal:
            return fail("refusal", "model declined the request")
        if comp.malformed:
            return fail("malformed_tool_call", comp.malformed)
        if not comp.tool_calls:
            final = comp.text
            break
        for c in comp.tool_calls:
            if c.name == "finish":
                final = str(c.args.get("summary", ""))
                break
            if stuck.observe(c.name, c.args):
                return fail("loop_detected", f"repeated {c.name} with the same arguments")
            try:
                content, is_error = await ctx.tools.execute(env, c.name, c.args, rationale=comp.text)
            except SchemaInvalid as e:
                return fail("schema_invalid", str(e))
            tool_msg = {"role": "tool", "tool_call_id": c.id, "name": c.name, "content": content, "is_error": is_error}
            messages.append(tool_msg)
            record(ctx, rid, tool_msg, trusted=False)
        if final is not None:
            # answer any calls that came after finish in the same turn, so transcripts stay well-formed
            break
    else:
        return fail("step_limit", f"no result after {max_steps} steps")

    return await _finish(ctx, task, rid, sb, out, fail, final)


async def _finish(ctx, task, rid, sb, out, fail, final: str) -> Outcome:
    """Checks Tandem runs on every result, whoever produced it."""
    out.final = final
    if task.get("output_schema"):
        try:
            jsonschema.validate(parse_json(final), task["output_schema"])
        except (ValueError, jsonschema.ValidationError) as e:
            return fail("schema_invalid", str(e).splitlines()[0][:500])
    if task.get("verify"):
        killswitch.check()
        code, output = await sandbox_mod.run_cmd(sandbox_mod.shell_argv(task["verify"]), sb.root, timeout=900)
        audit.log(ctx.conn, f"agent:{rid}", "verify", {"command": task["verify"], "exit": code,
                                                        "tail": output[-500:]}, task_id=task["id"], run_id=rid)
        if code != 0:
            return fail("tests_failed", f"`{task['verify']}` exited {code}:\n{output[-3000:]}")
    if task.get("criteria"):
        from .. import criteria
        if criteria.commands(task):
            problem = await criteria.run_commands(ctx, task, rid, sb)
            if problem:  # a failed "done when" command is a failed verify: an objective signal
                return fail("tests_failed", problem)
    out.diff = sb.diff()
    out.ok = True
    end_run(ctx, rid, "succeeded", diff=out.diff)
    return out


async def _harness(ctx, task, route, rid, messages, out, fail, sb) -> Outcome | None:
    from . import harness
    res = await harness.run(ctx, task, route, rid, sb, messages)
    if res is None:
        audit.log(ctx.conn, "router", "harness_declined", {"fallback": "builtin"}, task_id=task["id"], run_id=rid)
        return None
    msg = {"role": "assistant", "content": res["final"],
           "tool_calls": [{"id": f"h{i}", "name": c.get("tool") or "?", "args": c.get("args") or {}}
                          for i, c in enumerate(res["log"])]}
    record(ctx, rid, msg, trusted=False)
    ctx.conn.execute("UPDATE runs SET steps=? WHERE id=?", (res["calls"] + 1, rid))
    out.transcript = messages + [msg]
    if res["exit"] != 0:
        return fail("harness_failed", f"{ctx.cfg.harness.local} exited {res['exit']}: {res['stderr'][-1500:]}")
    if not res["final"] and not res["calls"]:
        return fail("harness_failed", f"{ctx.cfg.harness.local} produced no answer and made no changes")
    return await _finish(ctx, task, rid, sb, out, fail, res["final"])


# ---------- the ladder ----------

def _local_capable(ctx: Ctx) -> bool:
    r = ctx.conn.execute("SELECT probes FROM system_profile WHERE id=1").fetchone()
    probe = json.loads(r[0]).get(ctx.cfg.local.model) if r else None
    return not (probe and probe.get("chat_only"))


async def run_task(ctx: Ctx, task_id: str) -> str:
    """Drive one task up the ladder until done, held, or failed. Returns the final task status."""
    tasks.set_status(ctx.conn, task_id, "running")
    rung, prior, sb = 1, None, None
    try:
        while True:
            task = tasks.get(ctx.conn, task_id)
            if router.pin_reason(ctx.cfg, task) and not task["pin_local"]:
                tasks.pin(ctx.conn, task_id, router.pin_reason(ctx.cfg, task))
                task = tasks.get(ctx.conn, task_id)
            route = router.decide(ctx.cfg, task, rung, claude_unavailable=ctx.gw.claude_unavailable(task=task),
                                  local_capable=_local_capable(ctx), prior_signal=prior.signal if prior else None)
            if route.provider == "claude":  # another person's task runs on their own account's model
                if ctx.cfg.claude.backend == "claude_code":
                    route.provider = "claude_code"
                    route.model = "Claude Code (subscription CLI)"
                    route.reason = f"{route.reason}; subscription CLI (unconfined host process)"
                else:
                    route.model = ctx.gw.remote_model(task, route.model)
            if route.action != "run":
                audit.log(ctx.conn, "router", "route", {"action": route.action, "rung": route.rung,
                                                        "reason": route.reason}, task_id=task_id)
                status = {"hold": "held_for_claude", "fail": "failed", "refuse": "cancelled"}[route.action]
                tasks.set_status(ctx.conn, task_id, status, route.reason)
                return status
            if sb is None:
                try:
                    sb = sandbox_for(ctx, task)
                except sandbox_mod.SandboxError as e:
                    tasks.set_status(ctx.conn, task_id, "failed", f"could not create sandbox: {e}")
                    return "failed"
            else:
                sb.reset()  # every attempt starts from the original state
            try:
                outcome = await attempt(ctx, task, route, prior, sb)
            except Unavailable as e:
                if route.provider == "local":
                    prior = Outcome(False, "", "local_unavailable", str(e))
                    rung = 3
                    continue
                tasks.set_status(ctx.conn, task_id, "held_for_claude", f"Claude unavailable: {e}")
                return "held_for_claude"
            except BudgetExceeded as e:
                audit.log(ctx.conn, "router", "budget_refused", {"reason": str(e)}, task_id=task_id)
                tasks.set_status(ctx.conn, task_id, "held_for_claude", f"over budget: {e}")
                return "held_for_claude"
            if outcome.ok and route.provider == "local" and router.needs_review(ctx.cfg, task):
                pinned = router.pin_reason(ctx.cfg, task)
                why_not = pinned or ctx.gw.claude_unavailable(ctx.cfg.claude.reviewer, task=task)
                if pinned:
                    audit.log(ctx.conn, "router", "review_skipped", {"reason": pinned}, task_id=task_id)
                elif why_not:
                    tasks.set_status(ctx.conn, task_id, "held_for_claude", f"needs Claude review but {why_not}")
                    return "held_for_claude"
                else:
                    from ..teams import review
                    ok, issues, review_rid = await review(ctx, task, outcome)
                    if not ok:
                        end_run(ctx, outcome.run_id, "failed", "reviewer_rejected", "; ".join(issues), outcome.diff)
                        prior = Outcome(False, review_rid, "reviewer_rejected", "; ".join(issues)[:2000],
                                        final=outcome.final, diff=outcome.diff, transcript=outcome.transcript)
                        rung = route.rung + 1
                        continue
            if outcome.ok:
                if task.get("criteria"):
                    from .. import criteria
                    await criteria.check_plain(ctx, task, outcome)  # never escalates
                tasks.set_status(ctx.conn, task_id, "done", outcome.final)
                await _remember(ctx, task, outcome)
                return "done"
            if outcome.signal == "budget":
                tasks.set_status(ctx.conn, task_id, "held_for_claude", f"over budget: {outcome.detail}")
                return "held_for_claude"
            prior, rung = outcome, route.rung + 1
    except killswitch.Killed:
        _mark_killed(ctx, task_id)
        return "cancelled"
    except PinnedLocal as e:  # should be unreachable: router never routes pinned tasks to Claude
        audit.log(ctx.conn, "router", "privacy_block", {"error": str(e)}, task_id=task_id)
        tasks.set_status(ctx.conn, task_id, "failed", f"blocked: {e}")
        return "failed"
    except asyncio.CancelledError:  # the daemon cancels tasks when the kill switch engages (or you stop one)
        cur = asyncio.current_task()
        _mark_killed(ctx, task_id, getattr(cur, "tandem_reason", None) or "halted by kill switch")
        raise
    except Exception as e:
        ctx.conn.execute("UPDATE runs SET status='failed', fail_signal='provider_error', fail_detail=?, ended_at=?"
                         " WHERE task_id=? AND status='running'", (repr(e)[:2000], now(), task_id))
        tasks.set_status(ctx.conn, task_id, "failed", f"error: {e!r}"[:2000])
        return "failed"


async def _remember(ctx: Ctx, task: dict, outcome: Outcome) -> None:
    """Episodic memory of what happened. Inherits the run's taint and the task's privacy."""
    if not ctx.memory:
        return
    r = ctx.conn.execute("SELECT tainted, provider FROM runs WHERE id=?", (outcome.run_id,)).fetchone()
    t = tasks.get(ctx.conn, task["id"])
    text = f"Task: {t['title']}\nHandled by: {r['provider']}\nOutcome: {outcome.final[:800]}"
    await ctx.memory.add("episodic", text, "run", outcome.run_id, untrusted=bool(r["tainted"]) or bool(t["inputs"]),
                         private=bool(t["pin_local"]), space_id=t.get("space_id"), owner_id=t.get("owner_id"))


def sandbox_for(ctx: Ctx, task: dict):
    """Team subtasks share their root task's sandbox, so steps build on each other."""
    if task.get("parent_id"):
        r = ctx.conn.execute("SELECT r.sandbox_ref FROM runs r WHERE r.task_id=? AND r.sandbox_ref IS NOT NULL"
                             " ORDER BY r.started_at DESC LIMIT 1", (task["parent_id"],)).fetchone()
        if r:
            sb = sandbox_mod.Sandbox.from_ref(r[0])
            sb.base = sandbox_mod._snapshot(sb.top, f"tandem: before {task['id']}")
            return sb
    return sandbox_mod.create(task["id"], task.get("scope_dir"))


def _mark_killed(ctx: Ctx, task_id: str, why: str = "halted by kill switch") -> None:
    ctx.conn.execute("UPDATE runs SET status='killed', ended_at=? WHERE task_id=? AND status='running'",
                     (now(), task_id))
    tasks.set_status(ctx.conn, task_id, "cancelled", why)
