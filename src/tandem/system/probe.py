"""Live check of a local model. Objective results only: did it emit valid JSON and a valid tool call?"""
from __future__ import annotations

import json
import time

import openai

from ..models.local import strip_think

JSON_PROMPTS = [
    ('Reply with only a JSON object with keys "city" (string) and "population" (integer) for Paris.',
     {"city": str, "population": int}),
    ('Reply with only a JSON object: {"items": [three fruit names as strings], "count": 3}.',
     {"items": list, "count": int}),
]
TOOL = {"type": "function", "function": {
    "name": "get_weather", "description": "Get current weather for a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}


def _json(text: str):
    t = strip_think(text).strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    s, e = t.find("{"), t.rfind("}")
    return json.loads(t[s:e + 1]) if s >= 0 < e else None


# Thinking models reason before answering; the probe measures answers, so ask servers that support it
# (llama.cpp, vLLM, SGLang) to skip thinking. Servers that don't know the field ignore it.
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}


async def probe(base_url: str, model: str, api_key: str = "local", timeout: float = 180) -> dict:
    c = openai.AsyncOpenAI(base_url=base_url, api_key=api_key or "local", timeout=timeout, max_retries=0)
    res = {"model": model, "ok": False, "tok_s": None, "latency_ms": None, "json_ok": 0,
           "json_total": len(JSON_PROMPTS), "tools_ok": False, "chat_only": False, "error": None}
    try:
        t0 = time.perf_counter()
        r = await c.chat.completions.create(model=model, max_tokens=2048, temperature=0, extra_body=NO_THINK, messages=[
            {"role": "user", "content": "Count from 1 to 30, numbers separated by spaces, nothing else."}])
        dt = time.perf_counter() - t0
        res["latency_ms"] = round(dt * 1000)
        toks = r.usage.completion_tokens if r.usage else None
        res["tok_s"] = round(toks / dt, 1) if toks else None
        for prompt, shape in JSON_PROMPTS:
            r = await c.chat.completions.create(model=model, max_tokens=4096, temperature=0, extra_body=NO_THINK,
                                                messages=[{"role": "user", "content": prompt}])
            try:
                obj = _json(r.choices[0].message.content or "")
                if obj and all(isinstance(obj.get(k), t) for k, t in shape.items()):
                    res["json_ok"] += 1
            except ValueError:
                pass
        r = await c.chat.completions.create(model=model, max_tokens=4096, temperature=0, extra_body=NO_THINK, tools=[TOOL], messages=[
            {"role": "user", "content": "What is the weather in Paris right now? Use the tool."}])
        for tc in r.choices[0].message.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
                if tc.function.name == "get_weather" and "paris" in str(args.get("city", "")).lower():
                    res["tools_ok"] = True
            except ValueError:
                pass
        res["chat_only"] = not res["tools_ok"]
        res["ok"] = res["tools_ok"] and res["json_ok"] == res["json_total"]
    except openai.APIError as e:
        res["error"] = f"{e.__class__.__name__}: {getattr(e, 'message', e)}"[:300]
    return res


async def embed_dim(base_url: str, model: str, api_key: str = "local") -> int | None:
    c = openai.AsyncOpenAI(base_url=base_url, api_key=api_key or "local", timeout=60, max_retries=0)
    try:
        r = await c.embeddings.create(model=model, input=["dimension check"])
        return len(r.data[0].embedding)
    except openai.APIError:
        return None
