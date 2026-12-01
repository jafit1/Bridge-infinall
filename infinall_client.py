"""Minimal async client for Infinall's web chat transport."""
from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx


class InfinallError(RuntimeError):
    pass


@dataclass(slots=True)
class Settings:
    base_url: str = "https://app.infinall.ai/api/v1/chat"
    access_token: str | None = None
    cookie: str | None = None
    workspace_id: str | None = None
    timeout_seconds: float = 90.0

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            base_url=os.getenv("INFINALL_BASE_URL", "https://app.infinall.ai/api/v1/chat").rstrip("/"),
            access_token=os.getenv("INFINALL_ACCESS_TOKEN") or None,
            cookie=os.getenv("INFINALL_COOKIE") or None,
            workspace_id=os.getenv("INFINALL_WORKSPACE_ID") or None,
            timeout_seconds=float(os.getenv("INFINALL_TIMEOUT_SECONDS", "90")),
        )


class InfinallClient:
    def __init__(self, settings: Settings):
        if not settings.access_token and not settings.cookie:
            raise InfinallError(
                "Set INFINALL_ACCESS_TOKEN or INFINALL_COOKIE before starting the API."
            )
        self.settings = settings

    def _headers(self) -> dict[str, str]:
        s = self.settings
        headers = {
            "Accept": "application/json",
            "Origin": "https://app.infinall.ai",
            "Referer": "https://app.infinall.ai/chat",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }
        if s.access_token:
            headers["Authorization"] = f"Bearer {s.access_token}"
        if s.cookie:
            headers["Cookie"] = s.cookie
        if s.workspace_id:
            headers["X-Workspace-Id"] = s.workspace_id
        return headers

    async def start_chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        conversation_id: str | None = None,
    ) -> tuple[str, str]:
        cid = conversation_id or f"conversation-{uuid.uuid4()}"
        history = [
            {"role": m["role"], "content": m.get("content", ""), "pinned": False}
            for m in messages[:-1]
            if m.get("role") in {"user", "assistant", "system"}
        ]
        prompt = next(
            (m.get("content", "") for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        if not isinstance(prompt, str) or not prompt.strip():
            raise InfinallError("The last user message must contain non-empty text.")

        # This is the multipart contract used by the site's own ChatShell bundle.
        fields = {
            "message": prompt,
            "conversation_id": cid,
            "model": model or "claude-opus-5-5",
            "history": json.dumps(history, separators=(",", ":")),
            "doc_ids": "[]",
            "user_seq": str(len(messages)),
            "brand_id": "",
            "title": prompt.strip()[:80],
            "time_zone": "UTC",
        }
        async with httpx.AsyncClient(timeout=self.settings.timeout_seconds) as client:
            response = await client.post(
                f"{self.settings.base_url}/api/chat",
                headers=self._headers(),
                data=fields,
            )
        if response.status_code in {401, 403}:
            raise InfinallError("Infinall rejected the credential; login again and update it.")
        if not response.is_success:
            raise InfinallError(f"POST /api/chat failed ({response.status_code}): {response.text[:500]}")
        try:
            run_id = response.json()["run_id"]
        except (ValueError, KeyError, TypeError) as exc:
            raise InfinallError(f"Invalid start response: {response.text[:500]}") from exc
        return cid, str(run_id)

    async def stream_answer(self, run_id: str) -> AsyncIterator[str]:
        after = 0
        async with httpx.AsyncClient(timeout=self.settings.timeout_seconds) as client:
            while True:
                async with client.stream(
                    "GET",
                    f"{self.settings.base_url}/api/runs/{run_id}/events",
                    params={"after": after},
                    headers={**self._headers(), "Accept": "text/event-stream"},
                ) as response:
                    if response.status_code in {401, 403}:
                        raise InfinallError("Infinall rejected the credential while reading events.")
                    if not response.is_success:
                        raise InfinallError(f"Event stream failed ({response.status_code}).")
                    buffer = ""
                    async for chunk in response.aiter_text():
                        buffer += chunk
                        *events, buffer = buffer.split("\n\n")
                        for raw_event in events:
                            event_id, text = parse_sse_event(raw_event)
                            if event_id is not None:
                                after = max(after, event_id)
                            if text is None or text == "[DONE]":
                                if text == "[DONE]" and event_id is None:
                                    return
                                continue
                            if text.startswith("{"):
                                try:
                                    event = json.loads(text)
                                except json.JSONDecodeError:
                                    continue
                                event_type = event.get("type")
                                if event_type == "error":
                                    raise InfinallError(str(event.get("message", "Infinall run failed.")))
                                if event_type == "run_end":
                                    return
                                continue
                            yield text


def parse_sse_event(raw: str) -> tuple[int | None, str | None]:
    """Parse the id and first data field exactly as the web client does."""
    event_id: int | None = None
    data: str | None = None
    for line in raw.replace("\r\n", "\n").split("\n"):
        if line.startswith("id:"):
            try:
                event_id = int(line[3:].strip())
            except ValueError:
                pass
        elif data is None and line.startswith("data:"):
            data = line[5:].strip()
    return event_id, data
