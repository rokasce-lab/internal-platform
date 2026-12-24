"""The orchestrator and the agents it routes to.

The orchestrator only routes (decision G15): it has no gateway tools, only one tool per agent, and calls several in the
same step when a question spans domains. What the agents are is in their files (manifests.py).
"""

import asyncio
import time
from collections.abc import Callable
from typing import Any

from ..core.messages import Answer, Chunk, Emit, for_model
from ..core.tracer import Span, Tracer
from ..gateways.mcp import _gateway
from ..gateways.model import Result, Tool, _call_external
from ..identity import auth
from ..identity.credentials import Asker
from . import manifests, prompts
from .loop import run_agent
from .manifests import DomainAgent, EntryPoint, ExternalAgent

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
                if not tools:
                    raise RuntimeError(
                        f"Whoever asked has no access to the {agent.label}: the MCP gateway offers none of its tools."
                    )
                history = [{"role": "user", "content": task}]
                result = await run_agent(
                    tracer, span.id, agent.instructions, history, tools, DOMAIN_MAX_STEPS, emit, agent.model
                )
            span.output = result.text
            span.attrs |= {"toolCalls": answer.tool_calls()} | _tokens(result)
        return state("done", text=result.text)

    return Tool(agent.id, agent.routing_description, TASK, run, answer_text)


def _external_tool(agent: ExternalAgent, tracer: Tracer) -> Tool:
    async def run(arguments: dict[str, Any], tool_span: Span, _progress: Callable[[Any], None]) -> dict[str, Any]:
        task, started = _task(arguments), time.monotonic()
        input = {"agentId": agent.agent_id, "task": task}
        with tracer.span("external", agent.id, tool_span.id, input, user=tracer.owner) as span:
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

    return Tool(agent.id, agent.routing_description, TASK, run, answer_text)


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
        entry_point: EntryPoint = "web_chat" if isinstance(asker, auth.User) else "tool_api"
        for agent in manifests.agents():
            if not agent.enabled or entry_point not in agent.entry_points:
                continue
            edited = {"routing_description": current[f"{agent.id}.description"].text}
            if isinstance(agent, DomainAgent):
                instructions = current[f"{agent.id}.instructions"]
                edited["instructions"] = instructions.text
                tools.append(_domain_tool(agent.model_copy(update=edited), instructions.version, asker, tracer))
            else:
                tools.append(_external_tool(agent.model_copy(update=edited), tracer))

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
