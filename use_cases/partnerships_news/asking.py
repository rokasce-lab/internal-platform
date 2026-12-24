"""A question to a model whose reply must be of a certain shape: how the search and the classify step both ask."""

from collections.abc import Callable
from typing import Any

from openai import BadRequestError, UnprocessableEntityError

from agent_chat.gateways import complete

from .checks import Malformed

REFUSED = (BadRequestError, UnprocessableEntityError)
"""The errors of a request that was turned down for what is in it, as a content filter does. Any other error is about
the service: it is left to the runner, which tries the step again."""

AGAIN = "That reply could not be used. {problem} Reply again with only the JSON object."


async def ask[T](
    messages: list[dict[str, Any]],
    read: Callable[[str], T],
    used: Callable[[int, int], None],
    model: str | None = None,
) -> T:
    """What `read` makes of the reply. When it raises Malformed, or the request is refused, the model gets one more try,
    told what was wrong with its reply unless it said nothing at all, as some models refuse a conversation with an empty
    message in it. After that, Malformed if there was a reply, else the refusal."""
    malformed = refused = None
    for _ in range(2):
        try:
            reply = await complete(messages, model)
        except REFUSED as error:
            refused = error
            continue
        used(reply.input_tokens, reply.output_tokens)
        try:
            return read(reply.text)
        except Malformed as error:
            malformed = error
            if reply.text.strip():
                messages = [
                    *messages,
                    {"role": "assistant", "content": reply.text},
                    {"role": "user", "content": AGAIN.format(problem=error)},
                ]
    raise malformed or refused
