"""Translate OpenAI tool definitions/results to and from prompt-only tool calls."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S | re.I)
FENCE_RE = re.compile(r"```(?:tool_call|json)?\s*(\{.*?\})\s*```", re.S | re.I)


@dataclass(slots=True)
class ParsedToolCall:
    name: str
    arguments: str


def _tool_spec(tool: dict[str, Any]) -> dict[str, Any]:
    function = tool.get("function") or {}
    return {
        "name": function.get("name", ""),
        "description": function.get("description", ""),
        "parameters": function.get("parameters", {"type": "object", "properties": {}}),
    }


def system_prompt(tools: list[dict[str, Any]]) -> str:
    specs = [_tool_spec(tool) for tool in tools]
    return (
        "You are connected through an OpenAI-compatible bridge. Tool execution happens on the client.\n"
        "When a tool is needed, emit one or more tool calls in this exact XML format:\n"
        '<tool_call>{"name":"tool_name","arguments":{"arg":"value"}}</tool_call>\n'
        "Rules:\n"
        "- Use only the tools listed below and follow their JSON schemas exactly.\n"
        "- You may emit several <tool_call> blocks for independent calls.\n"
        "- A short text preamble is allowed before the calls.\n"
        "- After tool results arrive, use them and continue the task.\n"
        "- Do not wrap tool_call blocks in Markdown fences.\n"
        "- Do not invent tool results.\n\n"
        f"AVAILABLE TOOLS:\n{json.dumps(specs, ensure_ascii=False, separators=(',', ':'))}"
    )


def _render_tool_calls(calls: list[dict[str, Any]]) -> str:
    rendered = []
    for call in calls:
        function = call.get("function") or {}
        rendered.append(
            json.dumps(
                {"name": function.get("name", ""), "arguments": function.get("arguments", "{}")},
                ensure_ascii=False,
            )
        )
    return "[Assistant requested tools: " + "; ".join(rendered) + "]"


def prepare_messages(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> tuple[list[dict[str, str]], str]:
    """Flatten OpenAI messages into Infinall user/assistant history and a current prompt."""
    if not messages:
        return [], ""

    current_index = len(messages) - 1
    history: list[dict[str, str]] = []
    for index, message in enumerate(messages[:current_index]):
        role = message.get("role")
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "\n".join(
                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                for part in content
            )
        if role == "system":
            history.append({"role": "user", "content": f"[System instructions]\n{content}"})
        elif role == "tool":
            name = message.get("name") or message.get("tool_call_id") or "tool"
            history.append({"role": "user", "content": f"[Tool result: {name}]\n{content}"})
        elif role == "assistant":
            merged = str(content)
            if message.get("tool_calls"):
                merged = (merged + "\n" + _render_tool_calls(message["tool_calls"])).strip()
            history.append({"role": "assistant", "content": merged})
        else:
            history.append({"role": "user", "content": str(content)})

    current = messages[current_index]
    role = current.get("role")
    content = current.get("content") or ""
    if isinstance(content, list):
        content = "\n".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in content
        )
    prompt = str(content)
    if role == "tool":
        name = current.get("name") or current.get("tool_call_id") or "tool"
        prompt = f"[Tool result: {name}]\n{prompt}\n\nContinue the task using this result."
    elif role == "assistant" and current.get("tool_calls"):
        prompt = _render_tool_calls(current["tool_calls"])

    if tools:
        prompt = f"{system_prompt(tools)}\n\nCURRENT REQUEST:\n{prompt}"
    return history, prompt


def _normalise_call(payload: Any, allowed: set[str]) -> ParsedToolCall | None:
    if not isinstance(payload, dict):
        return None
    name = payload.get("name") or (payload.get("function") or {}).get("name")
    arguments = payload.get("arguments")
    if arguments is None:
        arguments = (payload.get("function") or {}).get("arguments", {})
    if not isinstance(name, str) or (allowed and name not in allowed):
        return None
    if isinstance(arguments, str):
        try:
            json.loads(arguments)
            encoded = arguments
        except json.JSONDecodeError:
            return None
    else:
        encoded = json.dumps(arguments, ensure_ascii=False)
    return ParsedToolCall(name=name, arguments=encoded)


def parse_tool_calls(text: str, allowed_names: set[str]) -> tuple[str, list[ParsedToolCall]]:
    """Extract valid calls; return visible text and parsed calls."""
    calls: list[ParsedToolCall] = []
    spans: list[tuple[int, int]] = []

    for match in TAG_RE.finditer(text):
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        candidates = payload if isinstance(payload, list) else [payload]
        parsed = [_normalise_call(item, allowed_names) for item in candidates]
        accepted = [item for item in parsed if item]
        if accepted:
            calls.extend(accepted)
            spans.append(match.span())

    if not calls:
        # Whole-response JSON is a common fallback when the model drops the XML tag.
        stripped = text.strip()
        if stripped.startswith("{"):
            try:
                payload = json.loads(stripped)
                candidates = payload.get("tool_calls") if isinstance(payload, dict) else None
                candidates = candidates or [payload]
                parsed = [
                    _normalise_call(item, allowed_names)
                    for item in (candidates if isinstance(candidates, list) else [candidates])
                ]
                accepted = [item for item in parsed if item]
                if accepted:
                    calls.extend(accepted)
                    spans.append((text.find(stripped), text.find(stripped) + len(stripped)))
            except json.JSONDecodeError:
                pass

    if not calls and "```" in text:
        for match in FENCE_RE.finditer(text):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            candidates = payload if isinstance(payload, list) else [payload]
            accepted = [item for item in (_normalise_call(x, allowed_names) for x in candidates) if item]
            if accepted:
                calls.extend(accepted)
                spans.append(match.span())

    if not calls:
        return text.strip(), []

    chunks: list[str] = []
    cursor = 0
    for start, end in sorted(spans):
        if start > cursor:
            chunks.append(text[cursor:start])
        cursor = max(cursor, end)
    chunks.append(text[cursor:])
    visible = re.sub(r"\n{3,}", "\n\n", "".join(chunks)).strip()
    return visible, calls
