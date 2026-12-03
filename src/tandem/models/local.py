"""OpenAI-compatible client for Ollama / llama.cpp / LM Studio / vLLM."""
from __future__ import annotations

import json
import os
import re

import openai

from ..db import new_id
from .gateway import Completion, ToolCall, Unavailable

THINK = re.compile(r"<think>.*?</think>", re.S)
CONTEXT_LIMIT = re.compile(
    r"(?:context_length_exceeded|maximum context length|exceeds the available context size|"
    r"request .* tokens .* exceeds)",
    re.I,
)


class ContextLimitExceeded(Exception):
    """The local server rejected a request because its prompt exceeds the configured context window."""


def _context_limit_error(error: openai.BadRequestError, cfg) -> ContextLimitExceeded | None:
    detail = str(error)
    if not CONTEXT_LIMIT.search(detail):
        return None
    configured = getattr(cfg, "ctx", None)
    if getattr(cfg, "managed", False):
        model = str(getattr(cfg, "model", "")).casefold()
        if configured and configured >= 1_010_000 and model == "qwen3.6-35b-a3b":
            remedy = ("Tandem is already configured for Qwen3.6 1M YaRN. Restart the model from Settings → Models "
                      "to apply it; if the request still does not fit, shorten the task/input.")
        elif model == "qwen3.6-35b-a3b":
            remedy = "Set Model context to 1M (YaRN) in Settings → Models, then retry the task."
        else:
            remedy = "Increase Model context in Settings → Models, or shorten the task/input."
    else:
        remedy = "Increase the context/window setting on your local model server, then retry the task."
    size = f" Tandem is configured for {configured:,} tokens." if isinstance(configured, int) else ""
    return ContextLimitExceeded(
        f"The request exceeds this model server's context window.{size} {remedy} "
        "Qwen3.6's 1M YaRN mode needs substantial system/GPU memory and is not supported by other models. "
        f"Provider detail: {detail[:500]}"
    )


def strip_think(text: str) -> str:
    return THINK.sub("", text).strip()


def to_openai(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                     for c in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def tool_defs(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["parameters"]}} for t in tools]


def _looks_like_tool_json(text: str, names: set[str]) -> bool:
    """Some local models print the tool call as text instead of emitting one."""
    t = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        obj = json.loads(t)
    except ValueError:
        return False
    return isinstance(obj, dict) and obj.get("name") in names


class LocalClient:
    def __init__(self, cfg, base_url: str | None = None):
        key = os.environ.get(cfg.api_key_env, "") if cfg.api_key_env else ""
        self.cfg = cfg
        self.client = openai.AsyncOpenAI(base_url=base_url or cfg.base_url, api_key=key or "local",
                                         timeout=cfg.timeout_s, max_retries=1)

    async def complete(self, model, messages, tools=None, strict=False) -> Completion:
        kw = {"model": model, "messages": to_openai(messages), "max_tokens": self.cfg.max_tokens}
        if tools:
            kw["tools"] = tool_defs(tools)
        if strict:
            kw["temperature"] = 0
        if not self.cfg.thinking:  # llama.cpp / vLLM / SGLang honour this; other servers ignore it
            kw["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        try:
            r = await self.client.chat.completions.create(**kw)
        except (openai.APIConnectionError, openai.APITimeoutError) as e:
            raise Unavailable(f"local model server unreachable ({e.__class__.__name__})") from e
        except openai.NotFoundError as e:
            raise Unavailable(f"model {model!r} not found on local server") from e
        except openai.BadRequestError as e:
            context_error = _context_limit_error(e, self.cfg)
            if context_error:
                raise context_error from e
            raise
        if not r.choices:
            return Completion(malformed="empty response")
        m = r.choices[0].message
        text = strip_think(m.content or "")
        names = {t["name"] for t in tools or []}
        calls, malformed = [], None
        for tc in m.tool_calls or []:
            fn = tc.function
            try:
                args = json.loads(fn.arguments or "{}")
                if not isinstance(args, dict):
                    raise ValueError
            except ValueError:
                malformed = f"tool call {fn.name!r} has arguments that are not a JSON object"
                continue
            if fn.name not in names:
                malformed = f"call to unknown tool {fn.name!r}"
                continue
            calls.append(ToolCall(tc.id or new_id(), fn.name, args))
        if names and not calls and not malformed and _looks_like_tool_json(text, names):
            malformed = "tool call written as text instead of a structured call"
        u = r.usage
        return Completion(text=text, tool_calls=calls, malformed=malformed,
                          tokens_in=getattr(u, "prompt_tokens", 0) or 0,
                          tokens_out=getattr(u, "completion_tokens", 0) or 0)

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        try:
            r = await self.client.embeddings.create(model=model, input=texts)
        except (openai.APIConnectionError, openai.APITimeoutError, openai.NotFoundError) as e:
            raise Unavailable(str(e)) from e
        return [d.embedding for d in r.data]
