"""How long a text is in what a run stores. That is JSON in ASCII, where a letter such as `é` or `Ж` takes 6 characters
and an emoji 12, so a limit on the text's own length would not keep a step's result within the platform's."""

import json


def json_length(text: str) -> int:
    """Without the quotes around it."""
    return len(json.dumps(text)) - 2


def cut(text: str, most: int) -> str:
    """As much of its beginning as takes at most `most` characters of JSON."""
    length = 0
    for position, character in enumerate(text):
        length += json_length(character)
        if length > most:
            return text[:position]
    return text
