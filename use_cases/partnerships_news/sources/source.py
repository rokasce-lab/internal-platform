"""What a news source is: something that is asked for recent articles about one company."""

from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from ..parameters import Company

type Used = Callable[[int, int], None]
"""Told the input and output tokens that a source's model call used, if it makes any."""


class NewsSource(Protocol):
    name: str  # as in PARTNERSHIPS_NEWS_SOURCE; in the run's result, so that a reader knows where its events are from

    async def articles(self, company: Company, since: date, used: Used) -> list[Any]:
        """Recent articles that mention the company, ideally from `since` on and each `{title, url, published,
        snippet}`. They are taken as found: the collect step checks each one (checks/articles.py). It raises when
        it can't find out, and the step is then tried again."""
        ...
