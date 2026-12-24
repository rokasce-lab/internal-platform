"""What a news source is: something that is asked for recent articles about one company."""

from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from ..parameters import Company

type Used = Callable[[int, int], None]
"""Told the input and output tokens that a source's model call used, if it makes any."""


class NewsSource(Protocol):
    name: str  # in the run's result, so that a reader knows where its events are from

    async def articles(self, company: Company, since: date, used: Used) -> list[Any]:
        """Recent articles that mention the company, ideally from `since` on and each `{title, url, published,
        snippet}`. They are taken as found: the collect step checks each one (checks/articles.py). It
        raises Malformed when its answer can't be read, and one of REFUSED (asking.py) when it won't answer for this
        company: the run then goes on without the company. Any other error fails the step, which is tried again."""
        ...
