"""
OpenAI-compatible bridge for Claude Code CLI.
Exposes /v1/chat/completions and /v1/models so Odysseus can use
the authenticated claude CLI as a local model endpoint.

Run with:
  python claude_bridge.py
Listens on http://localhost:9000
"""

import asyncio
import json
import subprocess
import time
import uuid
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()

CLAUDE_BIN = "/home/theroachhouse/.local/bin/claude"
MODEL_ID = "claude-code"

# Working directory the embedded Claude runs in (tool access is rooted here).
WORK_DIR = "/home/theroachhouse"

# Tool/permission flags applied to every spawn. Full bypass: all tools allowed,
# no permission prompts (Odysseus can't surface them anyway). Dial back to an
# allowlist by replacing this with e.g. ["--allowedTools", "Read Glob Grep"].
PERMISSION_FLAGS = ["--dangerously-skip-permissions"]


@app.get("/v1")
def v1_root():
    return {"object": "api", "version": "v1"}


@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [{
            "id": MODEL_ID,
            "object": "model",
            "created": int(time.time()),
            "owned_by": "anthropic",
        }]
    }


def _messages_to_prompt(messages: list) -> str:
    """Flatten OpenAI message list into a plain text prompt for claude CLI."""
    parts = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if isinstance(content, list):
            # Handle vision/multi-part content — extract text parts only
            content = " ".join(
                c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"
            )
        if role == "system":
            parts.append(f"[System]: {content}")
        elif role == "assistant":
            parts.append(f"[Assistant]: {content}")
        else:
            parts.append(content)
    return "\n\n".join(parts)


async def _stream_claude(prompt: str, system: str | None) -> AsyncIterator[str]:
    """Run claude --print --output-format stream-json and yield SSE chunks."""
    cmd = [
        CLAUDE_BIN,
        "--print",
        "--output-format", "stream-json",
        "--verbose",  # required for stream-json
        *PERMISSION_FLAGS,
    ]
    if system:
        cmd += ["--append-system-prompt", system]

    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:8]}"
    created = int(time.time())

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=WORK_DIR,
    )

    proc.stdin.write(prompt.encode())
    await proc.stdin.drain()
    proc.stdin.close()

    # Send role delta first
    yield _sse_chunk(chunk_id, created, {"role": "assistant", "content": ""})

    emitted = ""
    async for raw in proc.stdout:
        line = raw.decode().strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue

        etype = event.get("type", "")

        # The claude CLI emits full assistant message(s) under type=="assistant",
        # not incremental content_block_delta events. Extract text blocks and
        # emit only the newly-added suffix so repeated assistant events don't
        # duplicate text.
        if etype == "assistant":
            blocks = event.get("message", {}).get("content", [])
            text = "".join(
                b.get("text", "") for b in blocks if b.get("type") == "text"
            )
            if text and text.startswith(emitted):
                new = text[len(emitted):]
                emitted = text
                if new:
                    yield _sse_chunk(chunk_id, created, {"content": new})
            elif text:
                emitted = text
                yield _sse_chunk(chunk_id, created, {"content": text})

        elif etype == "result":
            # Final event. If nothing streamed (e.g. only result carried text),
            # fall back to the result field.
            if not emitted:
                text = event.get("result", "")
                if text:
                    yield _sse_chunk(chunk_id, created, {"content": text})
            yield _sse_chunk(chunk_id, created, {}, finish_reason="stop")
            yield "data: [DONE]\n\n"
            break

    await proc.wait()


def _sse_chunk(chunk_id: str, created: int, delta: dict, finish_reason=None) -> str:
    payload = {
        "id": chunk_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": MODEL_ID,
        "choices": [{
            "index": 0,
            "delta": delta,
            "finish_reason": finish_reason,
        }]
    }
    return f"data: {json.dumps(payload)}\n\n"


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    stream = body.get("stream", False)

    # Pull system message out separately if present
    system = None
    filtered = []
    for m in messages:
        if m.get("role") == "system":
            system = m.get("content", "")
        else:
            filtered.append(m)

    prompt = _messages_to_prompt(filtered)

    if stream:
        return StreamingResponse(
            _stream_claude(prompt, system),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Non-streaming: collect all output
    cmd = [CLAUDE_BIN, "--print", "--output-format", "json", *PERMISSION_FLAGS]
    if system:
        cmd += ["--append-system-prompt", system]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=WORK_DIR,
    )
    stdout, _ = await proc.communicate(input=prompt.encode())

    try:
        result = json.loads(stdout.decode())
        text = result.get("result", stdout.decode())
    except json.JSONDecodeError:
        text = stdout.decode()

    return JSONResponse({
        "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": MODEL_ID,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=9000)
