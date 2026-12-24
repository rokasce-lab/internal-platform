"""A model's verdict on one article, made into what the classify step keeps."""

from typing import Any

from .lengths import cut
from .replies import Malformed, as_object

MAX_WHY = 300
"""In characters of JSON (lengths.py)."""


def verdict(reply: str, event_types: dict[str, str]) -> dict[str, Any]:
    """`{outcome: "off_topic"}` for an article that is not about the company, else `{outcome: "event", event_type,
    score, why}`. Malformed when the reply is not `{about_company, event_type, score, why}` with a type from the list,
    a score from 0 to 100 and a reason: nothing is guessed."""
    given = as_object(reply)
    about = given.get("about_company")
    if not isinstance(about, bool):
        raise Malformed("`about_company` must be true or false.")
    if not about:
        return {"outcome": "off_topic"}

    event_type, score, why = given.get("event_type"), given.get("score"), given.get("why")
    if not isinstance(event_type, str) or event_type not in event_types:
        raise Malformed(f"`event_type` must be one of {', '.join(event_types)}.")
    if isinstance(score, bool) or not isinstance(score, int | float) or score != score // 1 or not 0 <= score <= 100:
        raise Malformed("`score` must be a whole number from 0 to 100.")
    if not isinstance(why, str) or not (why := " ".join(why.split())):
        raise Malformed("`why` must be one line of text.")
    return {"outcome": "event", "event_type": event_type, "score": int(score), "why": cut(why, MAX_WHY)}
