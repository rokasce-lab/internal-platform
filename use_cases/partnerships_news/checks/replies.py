"""A model's reply as the JSON object it was asked for."""

import json
from typing import Any


class Malformed(ValueError):
    """The reply isn't what was asked for. It says what is wrong, for the model's second try and for the record."""


def as_object(text: str) -> dict[str, Any]:
    """The object in the reply. Models like to wrap one in a code fence or in a sentence, so it is what stands between
    the first `{` and the last `}`."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise Malformed("The reply has no JSON object.")
    try:
        found = json.loads(text[start : end + 1])
    except ValueError as error:
        raise Malformed(f"The reply is not valid JSON: {error}") from None
    if not isinstance(found, dict):
        raise Malformed("The reply is not a JSON object.")
    return found
