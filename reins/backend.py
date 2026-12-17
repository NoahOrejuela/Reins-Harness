"""Talking to the model server: streaming chat calls, nothing else.

To support a different backend (native Ollama API, transformers, a cloud API),
replace stream_chat and warm_up. stream_chat must yield:
    ("text", chunk)   for each piece of reply text
    ("tick", None)    for each other streamed piece (used for the tok/s readout)
    ("done", [calls]) once, at the end; calls are {"id", "name", "args"} dicts
"""
import json
import re
import urllib.request

from .tools import TOOLS, schema


def _post(agent, body, stream):
    req = urllib.request.Request(
        agent.endpoint.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {agent.api_key}"})
    return urllib.request.urlopen(req, timeout=600 if stream else 300)


def _body(agent, messages, tool_names, **overrides):
    body = {"model": agent.model, "messages": messages, **agent.params, **overrides}
    if tool_names:
        # Same tools in the same order every time: the server can then reuse its
        # cached copy of the prompt's start instead of re-reading it each turn.
        body["tools"] = [schema(TOOLS[t]) for t in tool_names]
    return body


def stream_chat(agent, tool_names, messages=None, extra_tools=()):
    """Stream one reply from an OpenAI-compatible /chat/completions endpoint.
    messages: send these instead of the agent's history (unattended mode builds its own).
    extra_tools: more schemas, for tools that aren't in the registry (unattended's note/done)."""
    calls, reasoning = {}, ""
    body = _body(agent, agent.messages() if messages is None else messages, tool_names, stream=True)
    if extra_tools:
        body["tools"] = body.get("tools", []) + list(extra_tools)
    with _post(agent, body, stream=True) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            delta = (json.loads(data).get("choices") or [{}])[0].get("delta", {})
            if chunk := delta.get("content"):
                yield "text", chunk
            elif delta:
                reasoning += delta.get("reasoning_content") or ""
                yield "tick", None
            for tc in delta.get("tool_calls") or []:   # arrives in pieces; stitch by index
                slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "name": "", "args": ""})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function", {})
                slot["name"] += fn.get("name") or ""
                args = fn.get("arguments") or ""
                slot["args"] += args if isinstance(args, str) else json.dumps(args)
    # llama.cpp moves anything inside <think> to reasoning_content. Qwen3 sometimes
    # writes its tool call there, even with /no_think; without this it is lost.
    yield "done", list(calls.values()) or text_calls(reasoning)


def warm_up(agent, tool_names):
    """Load the model into memory and pre-read the system prompt and tool list.

    Asks for a single token, so it costs about as much as reading the prompt.
    Afterwards the server has the model loaded and the prompt's start cached,
    so the user's first real message only has to read the new text.
    """
    messages = agent.messages()[:1] + [{"role": "user", "content": "hi"}]
    with _post(agent, _body(agent, messages, tool_names, stream=False, max_tokens=1), stream=False) as resp:
        resp.read()


def text_calls(text):
    """Fallback for servers that leave Qwen's <tool_call>{json}</tool_call> in the text."""
    out = []
    for m in re.finditer(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S):
        try:
            c = json.loads(m.group(1))
            out.append({"id": "", "name": c.get("name", ""), "args": json.dumps(c.get("arguments", {}))})
        except json.JSONDecodeError:
            pass
    return out
