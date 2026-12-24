"""An article as a source gave it, made into what the steps hand on: `{title, url, published, snippet}`."""

from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

from .lengths import cut, json_length

MAX_TITLE = 500
MAX_URL = 500
MAX_SNIPPET = 750
"""All three in characters of JSON (lengths.py)."""


def article(item: Any, since: date) -> dict[str, Any] | None:
    """None for what can't be used: no title, no web address, or dated before `since`. An article without a date that
    can be read is kept, with `published` as None. The address must be http or https, as it ends up as a link on
    someone's page."""
    if not isinstance(item, dict):
        return None
    title, url = cut(_line(item.get("title")), MAX_TITLE), item.get("url")
    if not title or not isinstance(url, str) or json_length(url := url.strip()) > MAX_URL:
        return None
    try:
        address = urlsplit(url)
        usable = address.scheme.lower() in ("http", "https") and address.hostname and (address.port or True)
    except ValueError:  # no address at all, or one with a port that is no number
        return None
    if not usable:
        return None
    published = _day(item.get("published"))
    if published and published < since:
        return None
    return {
        "title": title,
        "url": url,
        "published": published.isoformat() if published else None,
        "snippet": cut(_line(item.get("snippet")), MAX_SNIPPET),
    }


def _line(value: Any) -> str:
    """On one line, without spaces around it; "" for what is no text."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _day(value: Any) -> date | None:
    """Of a date or a time in ISO format, such as 2026-12-24 or 2026-12-24T08:00:00Z."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.strip()).date()
    except ValueError:
        return None
