"""One agent run: call the model, run the tools it asks for (one step's tools in parallel), repeat until it answers.

Every model call goes out through nexos.ai's OpenAI-compatible API. Every agent uses the same model unless its file names
another, so the eval comparison measures the harness, not the model (decision G11).
"""

import asyncio
from typing import Any

from openai import AsyncOpenAI

from ..core import settings
from ..core.messages import Emit
from ..core.tracer import Tracer, error_text
from ..gateways.model import Result, Tool, _arguments, _call_model
from ..identity.credentials import NoDataAccess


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
