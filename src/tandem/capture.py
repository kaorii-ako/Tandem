"""Quick capture: "remind me ..." or "todo ..." typed in a Life space.

With Linear connected (and allowed in the space), it makes one Linear issue through the normal tool path, so the
write waits in the approval queue like any other external action. Without Linear, it keeps a reminder in the
space's memory (a local note, nothing leaves the machine), which the daily brief reads.
No model is involved: the words you typed are the issue title, exactly.
"""
from __future__ import annotations

import re

from . import audit, connectors, tasks
from .router import Route

PATTERN = re.compile(r"^\s*(?:remind me(?: to)?|todo|to-do|to do)\s*[:,-]?\s+(.+)$", re.I | re.S)
TAG = "capture"


def match(text: str) -> str | None:
    m = PATTERN.match(text)
    return " ".join(m.group(1).split())[:200] if m else None


async def run(ctx, task_id: str) -> str:
    from .agent.loop import end_run, start_run
    from .tools.registry import Env
    t = tasks.get(ctx.conn, task_id)
    what = t["title"].removeprefix("Capture: ")
    tasks.set_status(ctx.conn, task_id, "running")
    rid = start_run(ctx, t, Route("run", 1, "local", "quick capture", "quick capture: your words, no model"))
    use_linear = (connectors.connected(ctx.cfg, "linear") and t.get("owner_admin", True)
                  and (t["space_accounts"] is None or "linear" in t["space_accounts"]))
    if use_linear:
        env = Env(ctx.cfg, ctx.conn, t, rid, None, extra={"memory": ctx.memory, "provider": "local"})
        from . import killswitch
        try:
            out, err = await ctx.tools.execute(env, "linear_create_issue", {"title": what}, "quick capture from chat")
        except killswitch.Killed:
            end_run(ctx, rid, "killed")
            tasks.set_status(ctx.conn, task_id, "cancelled", "halted by kill switch")
            return "cancelled"
        end_run(ctx, rid, "failed" if err else "succeeded")
        if err:
            tasks.set_status(ctx.conn, task_id, "failed", f"Not captured. {out}")
            return "failed"
        tasks.set_status(ctx.conn, task_id, "done", f"Added to Linear: {what}\n\n{out.split('>', 1)[-1].strip()[:300]}")
        return "done"
    await ctx.memory.add("semantic", f"Reminder: {what}", "user", f"capture:{task_id}", untrusted=False,
                         private=True, actor="human:capture", space_id=t.get("space_id"), owner_id=t.get("owner_id"))
    end_run(ctx, rid, "succeeded")
    audit.log(ctx.conn, "capture", "reminder_saved", {"chars": len(what)}, task_id=task_id)
    tasks.set_status(ctx.conn, task_id, "done", f"Saved as a reminder in this space: {what}\n\n"
                                              "Connect Linear in Settings to turn reminders into issues.")
    return "done"
