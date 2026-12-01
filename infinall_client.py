"""Minimal async client for Infinall's web chat transport."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from tool_protocol import prepare_messages


STATE_FILE = os.path.join(os.path.dirname(__file__), ".infinall-auth.json")


class InfinallError(RuntimeError):
    pass


def load_auth_state() -> dict[str, Any]:
    try:
        with open(STATE_FILE, encoding="utf-8") as file:
            state = json.load(file)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_auth_state(token: str, cookie: str, fetched_at: float) -> None:
    payload = {"access_token": token, "refresh_cookie": cookie, "fetched_at": fetched_at}
    try:
        fd, temporary = tempfile.mkstemp(dir=os.path.dirname(STATE_FILE), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file)
        os.replace(temporary, STATE_FILE)
    except OSError:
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
        state = load_auth_state()
        return cls(
            base_url=os.getenv("INFINALL_BASE_URL", "https://app.infinall.ai/api/v1/chat").rstrip("/"),
            access_token=state.get("access_token") or os.getenv("INFINALL_ACCESS_TOKEN") or None,
            cookie=state.get("refresh_cookie") or os.getenv("INFINALL_COOKIE") or None,
            workspace_id=os.getenv("INFINALL_WORKSPACE_ID") or None,
            timeout_seconds=float(os.getenv("INFINALL_TIMEOUT_SECONDS", "90")),
        )


class InfinallClient:
    _shared_access_token: str | None = None
    _shared_refresh_cookie: str | None = None
    _shared_token_fetched_at = 0.0

    def __init__(self, settings: Settings):
        if not settings.access_token and not settings.cookie:
            raise InfinallError(
                "Set INFINALL_ACCESS_TOKEN or INFINALL_COOKIE before starting the API."
            )
        self.settings = settings
        cls = type(self)
        if settings.access_token:
            cls._shared_access_token = settings.access_token
            state = load_auth_state()
            cls._shared_token_fetched_at = float(state.get("fetched_at") or time.time())
        if settings.cookie:
            cls._shared_refresh_cookie = settings.cookie
        self._access_token = cls._shared_access_token

    async def _ensure_access_token(self, force_refresh: bool = False) -> None:
        cls = type(self)
        # Access tokens currently live 15 minutes. Reuse one for 12 minutes.
        fresh = cls._shared_access_token and time.time() - cls._shared_token_fetched_at < 720
        if fresh and not force_refresh:
            self._access_token = cls._shared_access_token
            return
        cookie = cls._shared_refresh_cookie or self.settings.cookie
        if not cookie:
            raise InfinallError("No access token or refresh cookie is configured.")
        for attempt in range(3):
            async with httpx.AsyncClient(timeout=self.settings.timeout_seconds) as client:
                response = await client.post(
                    "https://app.infinall.ai/api/v1/auth/refresh",
                    headers={
                        "Cookie": cookie,
                        "Origin": "https://app.infinall.ai",
                        "Referer": "https://app.infinall.ai/chat",
                    },
                )
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
            break
        if not response.is_success:
            raise InfinallError(f"Infinall credential refresh failed ({response.status_code}); service unavailable or login required.")
        try:
            self._access_token = response.json()["data"]["accessToken"]
        except (ValueError, KeyError, TypeError) as exc:
            raise InfinallError("Infinall refresh returned no access token.") from exc
        cls._shared_access_token = self._access_token
        cls._shared_token_fetched_at = time.time()
        rotated = response.cookies.get("refresh_token")
        if rotated:
            cls._shared_refresh_cookie = f"refresh_token={rotated}"
            self.settings.cookie = cls._shared_refresh_cookie
        save_auth_state(
            cls._shared_access_token,
            cls._shared_refresh_cookie or cookie,
            cls._shared_token_fetched_at,
        )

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
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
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
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str]:
        cid = conversation_id or f"conversation-{uuid.uuid4()}"
        prepared_history, prompt = prepare_messages(messages, tools or [])
        history = [{**item, "pinned": False} for item in prepared_history]
        if not prompt.strip():
            raise InfinallError("The current request must contain non-empty text.")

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
        await self._ensure_access_token()
        async with httpx.AsyncClient(timeout=self.settings.timeout_seconds) as client:
            for attempt in range(3):
                response = await client.post(
                    f"{self.settings.base_url}/api/chat",
                    headers=self._headers(),
                    data=fields,
                )
                if response.status_code == 401 and self.settings.cookie:
                    await self._ensure_access_token(force_refresh=True)
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt < 2:
                        await asyncio.sleep(2 ** attempt)
                        continue
                break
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
        await self._ensure_access_token()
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
                                    event = None
                                if isinstance(event, dict) and "type" in event:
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
    if data and data.startswith('"'):
        try:
            decoded = json.loads(data)
            if isinstance(decoded, str):
                data = decoded
        except json.JSONDecodeError:
            pass
    return event_id, data
