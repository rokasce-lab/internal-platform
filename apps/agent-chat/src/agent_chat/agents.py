"""The orchestrator and the agents it routes to.

The orchestrator only routes (decision G15): it has no gateway tools, only one tool per agent, and calls several in the
same step when a question spans domains. What the agents are is in definitions.py.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, cast

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import RequestParamsMeta

from . import auth, prompts, settings
from .definitions import DOMAIN_AGENTS, EXTERNAL_AGENTS, DomainAgent, ExternalAgent
from .loop import NoDataAccess, Result, Tool, run_agent
from .messages import Answer, Chunk, Emit, for_model
from .tracer import Span, Tracer

ORCHESTRATOR_MAX_STEPS = 6
DOMAIN_MAX_STEPS = 15
PROGRESS_S = 0.2  # a running agent's text reaches the page this often: each update carries the whole message


TASK = {
    "type": "object",
    "properties": {
        "task": {
            "type": "string",
            "description": "A self-contained task for the agent: the full question, with any time range, filters and "
            "context from the conversation. The agent does not see the conversation.",
        }
    },
    "required": ["task"],
    "additionalProperties": False,
}


def _task(arguments: dict[str, Any]) -> str:
    task = arguments.get("task")
    if not isinstance(task, str) or not task.strip():
        raise ValueError('"task" is required: the full question as text.')
    return task


def answer_text(run: dict[str, Any]) -> str:
    """The agent's final answer, which is all the orchestrator's model sees."""
    texts = [part["text"] for part in (run.get("message") or {"parts": []})["parts"] if part["type"] == "text"]
    return run.get("text") or (texts[-1] if texts else "") or f"{run['label']} returned no answer."


async def _say_status(response: httpx2.Response) -> None:
    """The MCP client's own errors leave the status out, and a wrong key would look like an outage."""
    if response.status_code in (401, 403) or response.status_code >= 500:
        await response.aread()
        # The error goes to the trace and the model, and an error page may repeat the credential.
        credential = response.request.headers["Authorization"].removeprefix("Bearer ")
        said = response.text.replace(credential, "[credential]")[:500]
        raise RuntimeError(f"MCP gateway: HTTP {response.status_code}: {said}")


type Asker = auth.User | auth.ApiCaller


def _gateway_key(asker: Asker, agent: DomainAgent) -> str:
    """What the agent shows the MCP gateway, by who is asking: a program its own service account, never the agent's."""
    if isinstance(asker, auth.ApiCaller):
        return _api_gateway_key(asker)
    if key := settings.optional(agent.key_variable):
        return key
    raise RuntimeError(f"No MCP gateway service account is configured for the {agent.label}.")


def _api_gateway_key(caller: auth.ApiCaller) -> str:
    if key := settings.pairs("API_GATEWAY_KEYS").get(caller.name):
        return key
    raise NoDataAccess(f'The API key "{caller.name}" has no data access configured (API_GATEWAY_KEYS).')


REQUEST_ID = "X-Request-Id"
_tool_span: ContextVar[str | None] = ContextVar("tool_span", default=None)
"""The span of the gateway tool call being made. The MCP client takes no headers per call, but it sends each request in
the context of the call that asked for it."""


async def _name_the_call(request: httpx2.Request) -> None:
    if span_id := _tool_span.get():
        request.headers[REQUEST_ID] = span_id


def _trace_context(tracer: Tracer, span: Span) -> RequestParamsMeta:
    """The `_meta` for a gateway request made for this span. Also records on the span what the request is sent with."""
    traceparent = tracer.traceparent(span)
    span.attrs |= {"requestId": span.id, "traceparent": traceparent}
    return cast(RequestParamsMeta, {"traceparent": traceparent})


@asynccontextmanager
async def _gateway(agent: DomainAgent, asker: Asker, tracer: Tracer, agent_span: Span) -> AsyncGenerator[list[Tool]]:
    """The gateway tools this agent may use, while the connection is open.

    Every request carries the id of the span it is made for, which joins the trace to the gateway's usage log: a tool
    call its own span's, the rest (handshake, tool list, goodbye) the agent's.
    """
    key = _gateway_key(asker, agent)
    url = settings.optional("MCP_GATEWAY_URL", "https://mcp.internal.example/mcp")
    prefix = settings.optional(agent.prefix_variable, agent.default_prefix)
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {key}", REQUEST_ID: agent_span.id})
    http.event_hooks = {"request": [_name_the_call], "response": [_say_status]}
    meta = _trace_context(tracer, agent_span)
    async with (
        http,
        # ToolHive's virtual MCP server expects the older initialize handshake: "legacy". A result that doesn't match its
        # tool's output schema is still an answer: the query has run.
        Client(streamable_http_client(url, http_client=http), mode="legacy", validate_tool_results=False) as client,
    ):

        def tool(name: str, description: str, parameters: dict[str, Any]) -> Tool:
            async def run(arguments: dict[str, Any], span: Span, _progress: Callable[[Any], None]) -> Any:
                with _tool_span.set(span.id):
                    result = await client.call_tool(name, arguments, meta=_trace_context(tracer, span))
                return result.model_dump(mode="json", by_alias=True, exclude_none=True)

            return Tool(name, description, parameters, run, _tool_text, dynamic=True)

        tools, cursor = [], None
        while True:
            page = await client.list_tools(cursor=cursor, meta=meta)
            tools += [
                tool(t.name, t.description or "", t.input_schema) for t in page.tools if t.name.startswith(prefix)
            ]
            cursor = page.next_cursor
            if not cursor:
                break
        yield tools


def _tool_text(result: dict[str, Any]) -> str:
    texts = [block["text"] for block in result.get("content", []) if block["type"] == "text"]
    return "\n".join(texts) or "The tool returned no text."


def _domain_tool(agent: DomainAgent, version: prompts.Version, asker: Asker, tracer: Tracer) -> Tool:
    async def run(arguments: dict[str, Any], tool_span: Span, progress: Callable[[Any], None]) -> dict[str, Any]:
        task, started, shown = _task(arguments), time.monotonic(), 0.0
        answer = Answer()

        def state(status: str, **more: Any) -> dict[str, Any]:
            return {
                "agent": agent.id,
                "label": agent.label,
                "status": status,
                "message": answer.message,
                "toolCalls": answer.tool_calls(),
                "durationMs": round((time.monotonic() - started) * 1000),
                **more,
            }

        def emit(chunk: Chunk) -> None:
            nonlocal shown
            answer.add(chunk)
            if chunk["type"] != "text-delta" or time.monotonic() - shown > PROGRESS_S:
                shown = time.monotonic()
                progress(state("running"))

        with tracer.span("agent", agent.id, tool_span.id, {"task": task}, promptVersion=version) as span:
            async with _gateway(agent, asker, tracer, span) as tools:
                span.attrs["gatewayTools"] = [tool.name for tool in tools]
                history = [{"role": "user", "content": task}]
                result = await run_agent(tracer, span.id, agent.instructions, history, tools, DOMAIN_MAX_STEPS, emit)
            span.output = result.text
            span.attrs |= {"toolCalls": answer.tool_calls()} | _tokens(result)
        return state("done", text=result.text)

    return Tool(agent.id, agent.description, TASK, run, answer_text)


def _external_tool(agent: ExternalAgent, asker: Asker, tracer: Tracer) -> Tool:
    async def run(arguments: dict[str, Any], tool_span: Span, _progress: Callable[[Any], None]) -> dict[str, Any]:
        task, started = _task(arguments), time.monotonic()
        input = {"agentId": agent.agent_id, "task": task}
        with tracer.span("external", agent.id, tool_span.id, input, user=tracer.owner) as span:
            if isinstance(asker, auth.ApiCaller):
                # Only a check: this agent reaches the gateway under its own identity, which a caller with no data access
                # must not borrow either.
                _api_gateway_key(asker)
            request = {"model": agent.agent_id, "messages": [{"role": "user", "content": task}]}
            response = await _call_external(agent, request)
            span.output = {"request": request, "response": response}
            usage = response.get("usage") or {}
            span.attrs |= {"inputTokens": usage.get("prompt_tokens"), "outputTokens": usage.get("completion_tokens")}
        return {
            "agent": agent.id,
            "label": agent.label,
            "status": "done",
            "text": response["choices"][0]["message"]["content"],
            "toolCalls": 0,
            "durationMs": round((time.monotonic() - started) * 1000),
        }

    return Tool(agent.id, agent.description, TASK, run, answer_text)


async def _call_external(agent: ExternalAgent, request: dict[str, Any]) -> dict[str, Any]:
    """A nexos agent is called on the chat completions endpoint with the agent id as `model`, authenticated with an
    agent-scope key in `X-Api-Key` (not the model key). Same call as legal-monitor/app/triage.py."""
    key = settings.optional("NEXOS_AGENT_API_KEY")
    if not key:
        raise RuntimeError(f"No nexos agent API key (NEXOS_AGENT_API_KEY) is configured for the {agent.label}.")
    base = settings.nexos_api_url()
    url = base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=30)) as client:
        answer = await client.post(url, json=request, headers={"X-Api-Key": key})
    if not answer.is_success:
        raise RuntimeError(f"{agent.label} returned HTTP {answer.status_code}: {answer.text[:500]}")
    try:
        response = answer.json()
        if response["choices"][0]["message"]["content"].strip():
            return response
    except ValueError, LookupError, TypeError, AttributeError:
        pass  # not the shape of an answer
    raise RuntimeError(f"{agent.label} returned no answer: {answer.text[:500]}")


def _tokens(result: Result) -> dict[str, int]:
    return {"inputTokens": result.input_tokens, "outputTokens": result.output_tokens}


# Added after the (admin-editable) prompt for tool API turns: the reply is read by a program, such as the eval runner, not
# drawn in the chat page.
API_OUTPUT_RULE = """

Output channel: this reply goes to a program through the tool API, not to the chat UI.
Charts are not rendered there: never write ```chart blocks, whatever the formatting rules
above say. Use plain GitHub-flavoured Markdown, with tables for several numbers."""


async def run_turn(
    tracer: Tracer, messages: list[dict[str, Any]], asker: Asker, emit: Emit = lambda chunk: None
) -> str:
    """Answers the last message with the orchestrator and records how the turn ended."""
    try:
        current = prompts.current()  # as admins last saved them, read once for the whole turn
        tools = []
        for agent in DOMAIN_AGENTS:
            description, instructions = current[f"{agent.id}.description"], current[f"{agent.id}.instructions"]
            edited = replace(agent, description=description.text, instructions=instructions.text)
            tools.append(_domain_tool(edited, instructions.version, asker, tracer))
        for agent in EXTERNAL_AGENTS:
            if agent.agent_id:
                edited = replace(agent, description=current[f"{agent.id}.description"].text)
                tools.append(_external_tool(edited, asker, tracer))

        roster = "\n".join(f"- {tool.name}: {tool.description}" for tool in tools)
        instructions = prompts.with_agents(current["orchestrator.instructions"].text, roster)
        if tracer.source == "api":
            instructions += API_OUTPUT_RULE
        attrs = {
            "agents": [tool.name for tool in tools],
            "user": tracer.owner,
            "channel": tracer.source,
            "promptVersions": {key: prompt.version for key, prompt in current.items()},
        }
        with tracer.span("agent", "orchestrator", None, {"instructions": instructions}, **attrs) as span:
            history = for_model(messages, answer_text)
            result = await run_agent(tracer, span.id, instructions, history, tools, ORCHESTRATOR_MAX_STEPS, emit)
            span.output = result.text
            span.attrs |= _tokens(result)
    except (Exception, asyncio.CancelledError) as error:
        tracer.finish(None, error)
        raise
    tracer.finish(result.text)
    return result.text
