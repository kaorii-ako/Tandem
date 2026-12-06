"""OpenAI-compatible client for Ollama / llama.cpp / LM Studio / vLLM."""
from __future__ import annotations

import json
import os
import re

import openai

from ..db import new_id
from .gateway import Completion, ToolCall, Unavailable

THINK = re.compile(r"<think>.*?</think>", re.S)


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


def _status_problem(e: openai.APIStatusError) -> str:
    """The server's own words are often a JSON blob; say what it means and what to do."""
    body = str(getattr(e, "message", "") or e).lower()
    if "context" in body and any(w in body for w in ("exceed", "too long", "too many", "size")):
        return ("this task is longer than the local model's context window; start a new chat, or raise local.ctx in "
                "tandem.yaml if your GPU has room")
    if e.status_code >= 500:
        return (f"the local model server failed (HTTP {e.status_code}); it may have run out of GPU memory. "
                "Run `tandem llama start` to restart it, or lower local.ctx in tandem.yaml or pick a smaller model")
    return f"the local model server refused the request (HTTP {e.status_code}): {str(e)[:200]}"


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
        except openai.APITimeoutError as e:
            raise Unavailable(f"the local model didn't answer within {self.cfg.timeout_s:g} s; it may be overloaded "
                              "or still loading (if it's just slow, raise local.timeout_s in tandem.yaml)") from e
        except openai.APIConnectionError as e:
            raise Unavailable("the local model server isn't running at "
                              f"{self.client.base_url}; start it (`tandem llama start` for a Tandem-managed model) and try again") from e
        except openai.NotFoundError as e:
            raise Unavailable(f"the local model server has no model called {model!r}; pick an installed one in "
                              "Settings › Models (`tandem models` lists them)") from e
        except openai.APIStatusError as e:
            raise Unavailable(_status_problem(e)) from e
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
