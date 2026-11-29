"""Shared eval harness: real router + agent loop, scripted (fake) models. Deterministic and free."""
from __future__ import annotations

import json
from pathlib import Path

from tandem import db, tasks
from tandem.agent.loop import Ctx, run_task
from tandem.config import Config, Match, Price
from tandem.models import fake
from tandem.models.gateway import Completion, Gateway


def script(items: list) -> list:
    out = []
    for it in items:
        if it == "bad_json":
            out.append(fake.bad_json())
        elif it == "offline":
            out.append(fake.offline())
        elif it == "refusal":
            out.append(Completion(refusal=True, tokens_in=10))
        elif "say" in it:
            out.append(fake.say(it["say"]))
        elif "finish" in it:
            out.append(fake.finish(it["finish"]))
        elif "call" in it:
            out.append(fake.call(it["call"], **it.get("args", {})))
        else:
            raise ValueError(f"unknown script item {it!r}")
    return out


def make_cfg(tmp: Path, d: dict) -> Config:
    cfg = Config()
    cfg.local.model = d.get("local_model", "fake-local")
    cfg.claude.worker = cfg.claude.reviewer = cfg.claude.planner = "fake-claude"
    cfg.claude.prices = {"fake-claude": Price(in_per_mtok=3, out_per_mtok=15)}
    cfg.claude.ask_first = d.get("ask_first", False)  # ladder evals test escalation; ask-first has its own tests
    cfg.budget.per_task_usd = d.get("per_task_usd", 1.0)
    cfg.router.pin_local = Match(tags=["private"], paths=[p.format(tmp=tmp) for p in d.get("pin_paths", [])])
    cfg.limits.max_steps = d.get("max_steps", 8)
    cfg.proactive.quiet_hours = d.get("quiet_hours", "")  # tests must not depend on the time of day
    for rule in d.get("autonomy", []):
        cfg.autonomy.append(type(cfg).model_fields["autonomy"].annotation.__args__[0](
            path=rule["path"].format(tmp=tmp), level=rule.get("level", "L1"), tools=rule.get("tools", [])))
    return cfg


def make_ctx(conn, cfg, local=None, claude=None, claude_enabled=True, **extra):
    clients = {"local": fake.FakeClient(script(local or [{"say": "ok"}]))}
    if claude_enabled:
        clients["claude"] = fake.FakeClient(script(claude or [{"say": "ok"}]))
    return Ctx(cfg=cfg, conn=conn, gw=Gateway(cfg, conn, clients), **extra), clients


async def run_def(d: dict, tmp: Path, make=make_ctx) -> dict:
    conn = db.connect(tmp / "eval.db", embed_dim=4)
    cfg = make_cfg(tmp, d)
    if d.get("local_chat_only"):
        conn.execute("INSERT INTO system_profile (id, probes, updated_at) VALUES (1, ?, 't')",
                     (json.dumps({cfg.local.model: {"chat_only": True}}),))
    for rel, content in (d.get("files") or {}).items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    ctx, clients = make(conn, cfg, d.get("local"), d.get("claude"), d.get("claude_enabled", True))
    scope = d["scope"].format(tmp=tmp) if d.get("scope") else None
    if scope:
        Path(scope).mkdir(parents=True, exist_ok=True)
    tid = tasks.create(conn, d["spec"], scope_dir=scope, tags=d.get("tags", []), verify=d.get("verify"),
                       output_schema=d.get("output_schema"), pin_local=d.get("pin_local", False),
                       inputs=d.get("inputs"))
    status = await run_task(ctx, tid)
    runs = [dict(r) for r in conn.execute("SELECT * FROM runs WHERE task_id=? ORDER BY started_at", (tid,))]
    t = tasks.get(conn, tid)
    return {"status": status, "task": t, "runs": runs, "conn": conn, "ctx": ctx,
            "claude_calls": len(clients["claude"].calls) if "claude" in clients else 0,
            "local_calls": len(clients["local"].calls), "clients": clients,
            "spent": sum(r["cost_usd"] for r in runs)}
