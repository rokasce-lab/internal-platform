"""The smallest useful workflow: the tests run it, and it shows how one is written."""

from typing import Any

from agent_chat.workflows import Step, StepContext, Workflow


async def split(context: StepContext) -> list[str]:
    return context.parameters["text"].split()


async def count(context: StepContext) -> dict[str, Any]:
    words = context.results["split"]
    return {"words": len(words), "longest": max(words, key=len, default="")}


WORD_COUNT = Workflow(
    "word-count", "1", (Step("split", split), Step("count", count, timeout_s=5)), allowed_api_keys=("evals", "other")
)
