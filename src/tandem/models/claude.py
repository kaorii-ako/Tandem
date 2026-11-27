"""Anthropic Messages API client. Model names, effort and limits come from config."""
from __future__ import annotations

import os

import anthropic

from .gateway import Completion, ToolCall, Unavailable


def to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    out: list[dict] = []

    def push(role, blocks):
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        if m["role"] == "user":
            push("user", [{"type": "text", "text": m["content"]}])
        elif m["role"] == "assistant":
            blocks = m.get("raw")  # exact blocks Claude sent, thinking included
            if not blocks:
                blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                           for c in m.get("tool_calls") or []]
            push("assistant", blocks or [{"type": "text", "text": "(no output)"}])
        elif m["role"] == "tool":
            push("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"],
                           "content": m["content"], "is_error": bool(m.get("is_error"))}])
    return system, out


def make_client(cfg):
    """One Claude client per sign-in method. Model names are the same on every platform."""
    if cfg.auth == "account":
        from ..config import Config
        from ..system.claude_auth import active_profile
        return anthropic.AsyncAnthropic(profile=active_profile(Config(claude=cfg)), timeout=cfg.timeout_s)
    if cfg.auth == "google_cloud":
        return anthropic.AsyncAnthropicGoogleCloud(project=cfg.gcp_project, workspace_id=cfg.gcp_workspace_id,
                                                   timeout=cfg.timeout_s)
    if cfg.auth == "vertex":
        return anthropic.AsyncAnthropicVertex(project_id=cfg.gcp_project, region=cfg.gcp_region,
                                              timeout=cfg.timeout_s)
    return anthropic.AsyncAnthropic(api_key=os.environ.get(cfg.api_key_env) or None, timeout=cfg.timeout_s)


class ClaudeClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = make_client(cfg)

    async def complete(self, model, messages, tools=None, strict=False) -> Completion:
        system, msgs = to_anthropic(messages)
        kw = {"model": model, "max_tokens": self.cfg.max_tokens, "messages": msgs,
              "output_config": {"effort": self.cfg.effort}}
        if self.cfg.auth != "vertex":  # Vertex: check availability before adding top-level caching
            kw["cache_control"] = {"type": "ephemeral"}  # agent loops resend the prefix every step
        if system:
            kw["system"] = system
        if tools:
            kw["tools"] = [{"name": t["name"], "description": t["description"],
                            "input_schema": t["parameters"]} for t in tools]
        try:
            r = await self.client.messages.create(**kw)
        except (anthropic.APIConnectionError, anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                anthropic.RateLimitError, anthropic.InternalServerError, anthropic.CredentialsError) as e:
            raise Unavailable(f"Claude unavailable ({e.__class__.__name__})") from e
        text = "".join(b.text for b in r.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in r.content if b.type == "tool_use"]
        u = r.usage
        return Completion(
            text=text, tool_calls=calls, refusal=r.stop_reason == "refusal",
            malformed="hit max_tokens mid tool call" if r.stop_reason == "max_tokens" and calls else None,
            tokens_in=u.input_tokens, tokens_out=u.output_tokens,
            cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0,
            cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
            raw=[b.to_dict() for b in r.content])
