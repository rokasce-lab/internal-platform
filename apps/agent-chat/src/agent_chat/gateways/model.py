"""The model gateway's client: one streamed model call through nexos.ai's OpenAI-compatible API, what a tool is to the
model, and the call to an agent hosted in nexos.ai. The loop that makes the calls is run/loop.py. Also one plain model
call for a workflow's step (`complete`), which is what a use case gets of this module."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx
from openai import AsyncOpenAI

from ..core import settings
from ..core.messages import Emit, assistant, clean
from ..core.tracer import Span, Tracer, step_span

if TYPE_CHECKING:  # named in a signature only: this layer imports nothing from `run`
    from ..run.manifests import ExternalAgent


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema
    run: Callable[[dict[str, Any], Span, Callable[[Any], None]], Awaitable[Any]]
    """run(arguments, its span, progress): progress shows an unfinished output on the page."""
    output_text: Callable[[Any], str]
    """What the model reads of the output."""
    dynamic: bool = False
    """The page shows tools it doesn't know by name (the gateway's) as dynamic ones."""

    def definition(self) -> dict[str, Any]:
        function = {"name": self.name, "description": self.description, "parameters": self.parameters}
        return {"type": "function", "function": function}


@dataclass
class Result:
    text: str = ""
    """The last step's text: empty when the run ended on its step limit."""
    input_tokens: int = 0
    output_tokens: int = 0


def _arguments(text: str) -> dict[str, Any] | None:
    """None when they aren't a JSON object."""
    try:
        arguments = json.loads(text or "{}")
    except ValueError:
        return None
    return arguments if isinstance(arguments, dict) else None


async def _call_model(
    client: AsyncOpenAI,
    model: str,
    tracer: Tracer,
    span_id: str,
    messages: list[dict[str, Any]],
    tools: dict[str, Tool],
    result: Result,
    emit: Emit,
) -> dict[str, Any]:
    """One streamed model call: emits its text and tool calls, adds its tokens to `result`, returns its message."""
    text, reasoning, text_id = "", "", str(uuid4())
    calls: list[dict[str, Any]] = []
    current: dict[int, dict[str, Any]] = {}  # the call each index is on: some providers send every call as index 0
    with tracer.span("model", model, span_id, {"messages": messages}, tools=list(tools)) as span:
        request: dict[str, Any] = {"model": model, "messages": messages, "stream_options": {"include_usage": True}}
        if tools:
            request["tools"] = [tool.definition() for tool in tools.values()]
        async with await client.chat.completions.create(**request, stream=True) as stream:
            async for part in stream:
                if part.usage:
                    span.attrs |= {
                        "inputTokens": part.usage.prompt_tokens,
                        "outputTokens": part.usage.completion_tokens,
                    }
                if not part.choices:
                    continue
                choice = part.choices[0]
                if choice.finish_reason:
                    span.attrs["finishReason"] = choice.finish_reason
                delta = choice.delta
                if not delta:  # some providers end with none
                    continue
                reasoning += (delta.model_extra or {}).get("reasoning_content") or ""
                if delta.content:
                    if not text:
                        emit({"type": "text-start", "id": text_id})
                    text += delta.content
                    emit({"type": "text-delta", "id": text_id, "delta": delta.content})
                for piece in delta.tool_calls or []:
                    name = piece.function.name or "" if piece.function else ""
                    call: dict[str, Any] | None = current.get(piece.index)
                    if call is None or (piece.id and piece.id != call["id"]):
                        call = {
                            "id": piece.id or str(uuid4()),
                            "type": "function",
                            "function": {"name": name, "arguments": ""},
                        }
                        current[piece.index] = call
                        calls.append(call)
                        dynamic = name in tools and tools[name].dynamic
                        emit(
                            {"type": "tool-input-start", "toolCallId": call["id"], "toolName": name, "dynamic": dynamic}
                        )
                    call["function"]["arguments"] += piece.function.arguments or "" if piece.function else ""
                    call |= piece.model_extra or {}  # Gemini wants its thought signature back (extra_content)
        if text:
            emit({"type": "text-end", "id": text_id})
        message = clean(assistant(text, calls))
        if reasoning:
            message["reasoning_content"] = reasoning  # some reasoning models want it back within the run
        span.output = message

    result.input_tokens += span.attrs.get("inputTokens") or 0
    result.output_tokens += span.attrs.get("outputTokens") or 0
    for call in calls:
        name = call["function"]["name"]
        arguments = _arguments(call["function"]["arguments"]) or {}  # run_tool tells the model when they are wrong
        dynamic = name in tools and tools[name].dynamic
        emit(
            {
                "type": "tool-input-available",
                "toolCallId": call["id"],
                "toolName": name,
                "input": arguments,
                "dynamic": dynamic,
            }
        )
    return message


async def _call_external(agent: ExternalAgent, request: dict[str, Any]) -> dict[str, Any]:
    """A nexos agent is called on the chat completions endpoint with the agent id as `model`, authenticated with an
    agent-scope key in `X-Api-Key` (not the model key). Same call as legal-monitor/app/triage.py."""
    key = settings.optional(agent.http.api_key_env)
    if not key:
        raise RuntimeError(f"No nexos agent API key ({agent.http.api_key_env}) is configured for the {agent.label}.")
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


@dataclass(frozen=True)
class Completion:
    """What one plain model call gave."""

    text: str  # empty when the model said nothing
    input_tokens: int = 0
    output_tokens: int = 0


async def complete(messages: list[dict[str, Any]], model: str | None = None) -> Completion:
    """One model call outside a chat turn, for a workflow's step: no tools and no stream. With the platform's model
    unless another of the gateway's is named, and with the platform's own key, so the caller needs none. The step
    counts what it used itself (StepContext.add_usage). A call that fails raises, as the client does.

    Called while the workflow runner runs a step, it is recorded as a span of that attempt, like an agent's model call
    in a turn's trace: the messages, the reply, the tokens, or the error."""
    model = model or settings.required("NEXOS_MODEL_ID")
    with step_span("model", model, {"messages": messages}) as span:
        async with AsyncOpenAI(base_url=settings.nexos_api_url(), api_key=settings.required("NEXOS_API_KEY")) as client:
            answer = await client.chat.completions.create(model=model, messages=messages)
        choice, used = answer.choices[0] if answer.choices else None, answer.usage
        reply = Completion(
            (choice.message.content if choice else None) or "",
            used.prompt_tokens if used else 0,
            used.completion_tokens if used else 0,
        )
        span.output = assistant(reply.text, [])
        span.attrs |= {"inputTokens": reply.input_tokens, "outputTokens": reply.output_tokens}
        if choice and choice.finish_reason:
            span.attrs["finishReason"] = choice.finish_reason
    return reply
