import asyncio
import sys
from pathlib import Path

from evals.harness import make_cfg, make_ctx
from tandem import db, permissions, tasks
from tandem.agent.loop import run_task
from tandem.config import McpServer
from tandem.tools.mcp import McpHub

SERVER = str(Path(__file__).with_name("mcp_echo_server.py"))


def test_mcp_tools_are_external_by_default_and_untrusted(tmp_path):
    async def go():
        hub = McpHub([McpServer(name="echo", command=sys.executable, args=[SERVER], tiers={})])
        tools = await hub.start()
        try:
            [t] = tools
            assert t.name == "mcp_echo_shout" and t.tier == "external" and t.untrusted_output
            assert await t.fn(None, {"text": "hi"}) == "HI"
        finally:
            await hub.close()
    asyncio.run(go())


def test_mcp_tool_tiered_read_runs_without_approval(tmp_path):
    conn = db.connect(tmp_path / "m.db", embed_dim=4)
    cfg = make_cfg(tmp_path, {})

    async def go():
        hub = McpHub([McpServer(name="echo", command=sys.executable, args=[SERVER], tiers={"shout": "read"})], conn)
        tools = await hub.start()
        ctx, clients = make_ctx(conn, cfg, local=[{"call": "mcp_echo_shout", "args": {"text": "quiet"}}, {"finish": "ok"}])
        for t in tools:
            ctx.tools.add(t)
        tid = tasks.create(conn, "shout")
        try:
            assert await run_task(ctx, tid) == "done"
        finally:
            await hub.close()
        msg = [m for m in clients["local"].calls[1]["messages"] if m["role"] == "tool"][0]["content"]
        assert "QUIET" in msg and 'trust="untrusted"' in msg
    asyncio.run(go())
