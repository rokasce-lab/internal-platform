"""One agent run: call the model, run the tools it asks for (one step's tools in parallel), repeat until it answers.

Every model call goes out through nexos.ai's OpenAI-compatible API. Every agent uses the same model unless its file names
another, so the eval comparison measures the harness, not the model (decision G11).
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from openai import AsyncOpenAI

from . import settings
from .messages import Emit, assistant, clean
from .tracer import Span, Tracer, error_text


class NoDataAccess(Exception):
    """Whoever asked may not use the agents. Ends the turn: the model could only guess at an answer."""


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


async def run_agent(
    tracer: Tracer,
    span_id: str,
    instructions: str,
    history: list[dict[str, Any]],
    tools: list[Tool],
    max_steps: int,
    emit: Emit,
    model: str | None = None,
) -> Result:
    """With the platform's model, unless another is named."""
    messages = [{"role": "system", "content": instructions}, *history]
    by_name = {tool.name: tool for tool in tools}
    result = Result()
    model = model or settings.required("NEXOS_MODEL_ID")

    async def run_tool(call: dict[str, Any]) -> dict[str, Any]:
        id, name = call["id"], call["function"]["name"]
        arguments = _arguments(call["function"]["arguments"])

        def show(output: Any, **more: Any) -> None:
            emit({"type": "tool-output-available", "toolCallId": id, "output": output, **more})

        try:
            with tracer.span(
                "tool", name, span_id, call["function"]["arguments"] if arguments is None else arguments
            ) as span:
                if arguments is None:
                    raise ValueError("The arguments must be a JSON object.")
                if name not in by_name:
                    raise ValueError(f"There is no tool {name}.")
                tool = by_name[name]
                span.output = await tool.run(arguments, span, lambda output: show(output, preliminary=True))
            show(span.output)
            content = tool.output_text(span.output)
        except NoDataAccess:
            raise
        except Exception as error:  # the model reads what went wrong and decides what to do
            content = error_text(error)
            emit({"type": "tool-output-error", "toolCallId": id, "errorText": content})
        return {"role": "tool", "tool_call_id": id, "content": content}

    async with AsyncOpenAI(base_url=settings.nexos_api_url(), api_key=settings.required("NEXOS_API_KEY")) as client:
        for _ in range(max_steps):
            emit({"type": "start-step"})
            message = await _call_model(client, model, tracer, span_id, messages, by_name, result, emit)
            result.text = message["content"] or ""
            calls = message.get("tool_calls", [])
            messages += [message, *await asyncio.gather(*map(run_tool, calls))]
            emit({"type": "finish-step"})
            if not calls:
                break
    return result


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
