"""MCP client: external tools from MCP servers. Every MCP tool is 'external' (approval) unless the config
tiers it lower, and every result is untrusted data."""
from __future__ import annotations

import re
from contextlib import AsyncExitStack

from .. import audit
from .registry import Tool


def _attr(obj, *names, default=None):
    for n in names:
        if getattr(obj, n, None) is not None:
            return getattr(obj, n)
    return default


class McpHub:
    def __init__(self, servers, conn=None):
        self.servers, self.conn = servers, conn
        self.stack = AsyncExitStack()
        self.tools: list[Tool] = []

    async def start(self) -> list[Tool]:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import get_default_environment, stdio_client
        for s in self.servers:
            try:
                env = {**get_default_environment(), **s.env} if s.env else None
                read, write = await self.stack.enter_async_context(
                    stdio_client(StdioServerParameters(command=s.command, args=s.args, env=env)))
                session = await self.stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                for t in (await session.list_tools()).tools:
                    name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp_{s.name}_{t.name}")[:64]
                    self.tools.append(Tool(
                        name, f"[MCP {s.name}] {t.description or t.name}",
                        _attr(t, "input_schema", "inputSchema", default={"type": "object"}),
                        s.tiers.get(t.name, "external"), self._caller(session, t.name), untrusted_output=True))
                if self.conn is not None:
                    audit.log(self.conn, "daemon", "mcp_connected", {"server": s.name, "tools": len(self.tools)})
            except Exception as e:  # a broken MCP server must not take the daemon down
                if self.conn is not None:
                    audit.log(self.conn, "daemon", "mcp_failed", {"server": s.name, "error": repr(e)[:300]})
        return self.tools

    @staticmethod
    def _caller(session, tool_name: str):
        async def call(env, args: dict) -> str:
            res = await session.call_tool(tool_name, args)
            text = "\n".join(c.text for c in (_attr(res, "content", default=[]) or []) if getattr(c, "text", None))
            if _attr(res, "is_error", "isError", default=False):
                raise ValueError(text or "MCP tool error")
            return text or "(no text content)"
        return call

    async def close(self) -> None:
        await self.stack.aclose()
