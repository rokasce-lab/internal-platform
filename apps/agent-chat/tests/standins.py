"""Stand-ins for what the app calls over HTTP: nexos.ai's models, the MCP gateway and business-context-service."""

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

gateway = MCPServer("gateway")


@gateway.tool(name="bq-finance_run_query")
def run_query(sql: str) -> str:
    """Runs SQL."""
    if "missing" in sql:
        raise ToolError("no such table")
    return "revenue: 42"


README = "# Finance\n" + "About this product.\n" * 20 + "Revenue is in the table billings.\n"


@gateway.tool(name="bq-finance_bash")
def bash(command: str) -> str:
    """Reads the business context files; long output is cut."""
    if command == "cat README.md":
        return README[:200] + "\n[output cut: read on with tail -c +201 README.md]"
    if command == "tail -c +201 README.md":
        return README[200:]
    raise ToolError(f"not in this stand-in: {command}")


@gateway.tool(name="bq-nordsec-base_run_query")
def other_query(sql: str) -> str:
    """Runs SQL elsewhere."""
    return "users: 7"


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"name": name, "arguments": json.dumps(arguments)}


def usual_model(messages: list[dict[str, Any]]) -> Any:
    """Finance questions go to the finance agent, which runs one query."""
    orchestrator, last = "You are the orchestrator" in messages[0]["content"], messages[-1]
    if last["role"] == "tool":
        return f"In short, {last['content']}" if orchestrator else f"I ran it: {last['content']}"
    return (
        [call("finance", task="Revenue in 2026?")] if orchestrator else [call("bq-finance_run_query", sql="SELECT 1")]
    )


class World:
    """What the stand-ins do and what reached them."""

    def __init__(self) -> None:
        self.model: Callable[[list[dict[str, Any]]], Any] = usual_model  # answers a text, tool calls, or a Response
        self.model_requests: list[dict[str, Any]] = []
        self.delay = 0.0
        self.last_chunk: dict[str, Any] = {}
        self.gateway_status = 0  # an error for every call
        self.gateway_goodbye = 0.0  # seconds to close a session
        self.service: tuple[int, dict[str, str]] = (200, {})
        self.service_requests: list[dict[str, Any]] = []


world = World()
app = FastAPI(lifespan=lambda _: gateway.session_manager.run())


@app.middleware("http")
async def gateway_moods(request: Request, call_next: Any) -> Response:
    if request.url.path == "/mcp":
        if world.gateway_status:
            return Response("who are you?", world.gateway_status)
        if request.method == "DELETE":
            await asyncio.sleep(world.gateway_goodbye)
    return await call_next(request)


@app.post("/v1/chat/completions")
async def completions(request: Request) -> Response:
    body = await request.json()
    world.model_requests.append(body | {"headers": dict(request.headers)})
    if "x-api-key" in request.headers:
        return JSONResponse({"choices": [{"message": {"content": "7 installs"}}], "usage": {"prompt_tokens": 1}})
    reply = world.model(body["messages"])
    if isinstance(reply, Response):
        return reply

    async def chunks() -> AsyncIterator[str]:
        def chunk(delta: dict[str, Any], finish: str | None = None, **more: Any) -> str:
            choices = [{"index": 0, "delta": delta, "finish_reason": finish}]
            whole = {
                "id": "c",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": body["model"],
                "choices": choices,
            }
            return f"data: {json.dumps(whole | more)}\n\n"

        if isinstance(reply, str):
            for word in reply.split(" "):
                await asyncio.sleep(world.delay)
                yield chunk({"content": word + " "})
        else:
            for i, asked in enumerate(reply):
                yield chunk({"tool_calls": [{"index": 0, "id": f"call-{i}-{len(body['messages'])}", "type": "function",
                                             "function": {"name": asked["name"], "arguments": ""}}]})  # fmt: skip
                half = len(asked["arguments"]) // 2
                for piece in (asked["arguments"][:half], asked["arguments"][half:]):
                    yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})
        yield chunk({}, "stop" if isinstance(reply, str) else "tool_calls")
        if world.last_chunk:
            yield chunk({}, **world.last_chunk)
        yield chunk({}, choices=[], usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})
        yield "data: [DONE]\n\n"

    return StreamingResponse(chunks(), media_type="text/event-stream")


@app.api_route("/service/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def service(request: Request) -> Response:
    raw = request.scope["raw_path"].decode() + "?" + request.scope["query_string"].decode()
    seen = {"method": request.method, "url": raw, "headers": dict(request.headers), "body": await request.body()}
    world.service_requests.append(seen)
    status, headers = world.service
    return JSONResponse({"detail": "from the service"}, status, headers)


app.mount("/", gateway.streamable_http_app())  # at /mcp


def serve(served: Any, port: int = 0) -> str:
    """Runs an app on its own thread until the tests end; returns its address."""
    server = uvicorn.Server(uvicorn.Config(served, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
