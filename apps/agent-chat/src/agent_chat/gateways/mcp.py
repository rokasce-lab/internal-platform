"""The MCP gateway's client: one connection for each run of an agent, the gateway tools that agent may use, and the ids
that join a trace to the gateway's usage log.

The app reaches the gateway with service accounts (G32, G34), or names the person to it (identity/delegation.py).
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, cast

import httpx2
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import RequestParamsMeta

from ..core import settings
from ..core.tracer import Span, Tracer
from ..identity import auth, delegation
from ..identity.credentials import Asker, _gateway_key
from ..identity.oidc import Person
from .model import Tool

if TYPE_CHECKING:  # named in signatures only: this layer imports nothing from `run`
    from ..run.manifests import DomainAgent


class NoAccess(Exception):
    """The gateway refused the person an agent works for."""


def _say_status(agent: DomainAgent, person: Person | None) -> Callable[[httpx2.Response], Awaitable[None]]:
    """The MCP client's own errors leave the status out, and a wrong key would look like an outage."""

    async def check(response: httpx2.Response) -> None:
        if response.status_code not in (401, 403) and response.status_code < 500:
            return
        await response.aread()
        # The error goes to the trace and the model: it doesn't say who the person is, nor repeat the credential, which
        # an error page may.
        said = response.text
        if credential := response.request.headers.get("Authorization", "").removeprefix("Bearer "):
            said = said.replace(credential, "[credential]")
        said = f"HTTP {response.status_code}: {said[:500]}"
        if response.status_code == 401:
            raise RuntimeError(
                f"The platform's credential for the {agent.label} was not accepted. This is a fault of the platform, "
                f"not of anyone's access rights: MCP gateway: {said}"
            )
        if response.status_code == 403 and person:
            raise NoAccess(f"The person who asked has no access through the {agent.label}: MCP gateway: {said}")
        raise RuntimeError(f"MCP gateway: {said}")

    return check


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

    Each run of an agent has its own connection, and so its own gateway session and tool list: they are never another
    person's. With delegation on, the gateway is told who the person is and decides what they may see. It never gets the
    service account key instead when it refuses them. A program's turn (the tool API) uses the program's own key.

    Every request carries the id of the span it is made for, which joins the trace to the gateway's usage log: a tool
    call its own span's, the rest (handshake, tool list, goodbye) the agent's.
    """
    headers, person, assertion = {REQUEST_ID: agent_span.id}, None, None
    if settings.names_the_person() and isinstance(asker, auth.User):
        person = Person(asker.subject, asker.email)
    agent_span.attrs["gatewayCredential"] = "person-assertion" if person else "service-key"
    if person:
        assertion = delegation.Assertion(person, agent.id, tracer.turn_id)
    else:
        headers["Authorization"] = f"Bearer {_gateway_key(asker, agent)}"
    url = settings.optional("MCP_GATEWAY_URL", "https://mcp.internal.example/mcp")
    prefix = agent.gateway.tool_prefix
    http = create_mcp_http_client(headers=headers, auth=assertion)
    http.event_hooks = {"request": [_name_the_call], "response": [_say_status(agent, person)]}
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
