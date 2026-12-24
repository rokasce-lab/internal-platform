"""The chat page's messages: AI SDK "UI messages", as its useChat sends, streams and shows them.

An answer goes to the page as chunks (the AI SDK's UI message stream, v1); `Answer` puts the same chunks together into
the message that is stored. Conversations stored by the earlier TypeScript server have this shape too.
"""

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

Chunk = dict[str, Any]
Emit = Callable[[Chunk], None]

STREAM_HEADERS = {"x-vercel-ai-ui-message-stream": "v1", "cache-control": "no-cache", "x-accel-buffering": "no"}
STREAM_END = "data: [DONE]\n\n"


def sse(chunk: Chunk) -> str:
    return f"data: {json.dumps(chunk, default=str)}\n\n"


class Answer:
    """An assistant message, built chunk by chunk."""

    def __init__(self) -> None:
        self.message: dict[str, Any] = {"id": str(uuid4()), "role": "assistant", "parts": []}
        self._open: dict[str, dict[str, Any]] = {}  # text parts by text id, tool parts by tool call id

    @property
    def parts(self) -> list[dict[str, Any]]:
        return self.message["parts"]

    def add(self, chunk: Chunk) -> None:
        match chunk["type"]:
            case "start":
                self.message["metadata"] = chunk.get("messageMetadata")
            case "start-step":
                self.parts.append({"type": "step-start"})
            case "text-start":
                self._start(chunk["id"], {"type": "text", "text": "", "state": "streaming"})
            case "text-delta":
                self._open[chunk["id"]]["text"] += chunk["delta"]
            case "text-end":
                self._open[chunk["id"]]["state"] = "done"
            case "tool-input-start":
                name = chunk["toolName"]
                kind = {"type": "dynamic-tool", "toolName": name} if chunk.get("dynamic") else {"type": f"tool-{name}"}
                part = kind | {"toolCallId": chunk["toolCallId"], "state": "input-streaming"}
                self._start(chunk["toolCallId"], part)
            case "tool-input-available":
                self._open[chunk["toolCallId"]].update(state="input-available", input=chunk["input"])
            case "tool-output-available":
                preliminary = chunk.get("preliminary", False)
                update = {"state": "output-available", "output": chunk["output"], "preliminary": preliminary}
                self._open[chunk["toolCallId"]].update(update)
            case "tool-output-error":
                part = self._open[chunk["toolCallId"]]
                part.pop("output", None)
                part.update(state="output-error", errorText=chunk["errorText"])

    def _start(self, id: str, part: dict[str, Any]) -> None:
        self._open[id] = part
        self.parts.append(part)

    def tool_calls(self) -> int:
        return sum(part["type"].startswith(("tool-", "dynamic-tool")) for part in self.parts)


def clean(value: Any) -> Any:
    """Without halves of surrogate pairs (an emoji cut in two), which JSON can carry but SQLite and UTF-8 can't."""
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value


def text_of(message: dict[str, Any]) -> str:
    return "".join(part["text"] for part in message["parts"] if part["type"] == "text").strip()


def user_message(text: str, id: str | None = None) -> dict[str, Any]:
    return {"id": id or str(uuid4()), "role": "user", "parts": [{"type": "text", "text": clean(text)}]}


def for_model(messages: list[dict[str, Any]], output_text: Callable[[Any], str]) -> list[dict[str, Any]]:
    """Stored messages as chat completions messages. Tool calls that never finished (a stopped turn) are left out."""
    history: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "user":
            history.append({"role": "user", "content": text_of(message)})
            continue
        steps: list[list[dict[str, Any]]] = [[]]
        for part in message["parts"]:
            if part["type"] == "step-start":
                steps.append([])
            else:
                steps[-1].append(part)
        for step in steps:
            text = "".join(part["text"] for part in step if part["type"] == "text")
            calls, results = [], []
            for part in step:
                if not part["type"].startswith("tool-"):
                    continue
                if part["state"] == "output-available" and not part.get("preliminary"):
                    content = output_text(part["output"])
                elif part["state"] == "output-error":
                    content = part["errorText"]
                else:
                    continue
                id, name = part["toolCallId"], part["type"].removeprefix("tool-")
                function = {"name": name, "arguments": json.dumps(part.get("input") or {})}
                calls.append({"id": id, "type": "function", "function": function})
                results.append({"role": "tool", "tool_call_id": id, "content": content})
            if text or calls:
                history.append(assistant(text, calls))
                history.extend(results)
    return history


def assistant(text: str, calls: list[dict[str, Any]]) -> dict[str, Any]:
    return (
        {"role": "assistant", "content": text or None, "tool_calls": calls}
        if calls
        else {"role": "assistant", "content": text}
    )
