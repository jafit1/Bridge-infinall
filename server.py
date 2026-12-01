"""OpenAI-compatible HTTP facade for an authenticated Infinall account."""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from infinall_client import InfinallClient, InfinallError, Settings


def load_dotenv() -> None:
    path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip())


load_dotenv()
app = FastAPI(title="Infinall OpenAI Bridge", version="1.0.0")


class ChatRequest(BaseModel):
    model: str = "claude-opus-5-5"
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False
    conversation_id: str | None = None


def authorize(authorization: str | None = Header(default=None)) -> None:
    required = os.getenv("API_KEY")
    if required and authorization != f"Bearer {required}":
        raise HTTPException(status_code=401, detail="Invalid local API key")


def get_client() -> InfinallClient:
    return InfinallClient(Settings.from_env())


@app.get("/health")
def health() -> dict[str, Any]:
    s = Settings.from_env()
    return {"status": "ok", "credential_configured": bool(s.access_token or s.cookie)}


@app.get("/v1/models", dependencies=[Depends(authorize)])
def models() -> dict[str, Any]:
    return {"object": "list", "data": [{"id": "claude-opus-5-5", "object": "model", "owned_by": "infinall"}]}


@app.post("/v1/chat/completions", dependencies=[Depends(authorize)])
async def chat_completions(body: ChatRequest, request: Request) -> Any:
    created = int(time.time())
    response_id = f"chatcmpl-{uuid.uuid4().hex}"
    try:
        client = get_client()
        conversation_id, run_id = await client.start_chat(
            body.messages, body.model, body.conversation_id
        )

        if body.stream:
            async def generate():
                metadata = {
                    "conversation_id": conversation_id,
                    "run_id": run_id,
                }
                yield f"event: infinall\ndata: {json.dumps(metadata)}\n\n"
                async for text in client.stream_answer(run_id):
                    if await request.is_disconnected():
                        return
                    chunk = {
                        "id": response_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": body.model,
                        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
                    }
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                final = {
                    "id": response_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": body.model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(final)}\n\ndata: [DONE]\n\n"

            return StreamingResponse(generate(), media_type="text/event-stream")

        parts = [text async for text in client.stream_answer(run_id)]
        content = "".join(parts)
        return {
            "id": response_id,
            "object": "chat.completion",
            "created": created,
            "model": body.model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "infinall": {"conversation_id": conversation_id, "run_id": run_id},
        }
    except InfinallError as exc:
        message = str(exc)
        status = 401 if "credential" in message.lower() else 502
        return JSONResponse(
            status_code=status,
            content={"error": {"message": message, "type": "infinall_error"}},
        )


if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
    )
