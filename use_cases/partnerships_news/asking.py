"""A question to a model whose reply must be of a certain shape: how the search and the classify step both ask."""

from collections.abc import Callable
from typing import Any

from openai import BadRequestError, UnprocessableEntityError

from agent_chat.gateways import complete

from .checks import Malformed, cut

REFUSED = (BadRequestError, UnprocessableEntityError)
"""An HTTP 400 or 422: the errors that turn down this one request, as a content filter does. Any other error is about
the service or the setup, such as a model id that the gateway doesn't know, and would meet the next question too."""
MAX_PROBLEM = 300
"""In characters of JSON (checks/lengths.py)."""

AGAIN = "That reply could not be used. {problem} Reply again with only the JSON object."


class NoAnswer(Exception):
    """The model gave none to this one question, in two tries, and this says why. Another question may well get
    one."""


async def ask[T](
    messages: list[dict[str, Any]],
    read: Callable[[str], T],
    used: Callable[[int, int], None],
    model: str | None = None,
) -> T:
    """What `read` makes of the reply. When it raises Malformed, or the request is refused, the model gets one more try,
    told what was wrong with its reply unless it said nothing at all, as some models refuse a conversation with an empty
    message in it. After that, NoAnswer. Any error but REFUSED is raised as it is, for the runner to try the step
    again."""
    problem = ""
    for _ in range(2):
        try:
            reply = await complete(messages, model)
        except REFUSED as error:
            problem = str(error)
            continue
        used(reply.input_tokens, reply.output_tokens)
        try:
            return read(reply.text)
        except Malformed as error:
            problem = str(error)
            if reply.text.strip():
                messages = [
                    *messages,
                    {"role": "assistant", "content": reply.text},
                    {"role": "user", "content": AGAIN.format(problem=problem)},
                ]
    raise NoAnswer(cut(problem, MAX_PROBLEM))
