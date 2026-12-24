"""A source that searches nothing: made-up articles, the same every time. For the tests, and for trying the workflow
out before a search is configured. Its articles say what they are, and their addresses lead nowhere."""

from datetime import date
from typing import Any

from ..parameters import Company
from .source import Used

ARTICLES: dict[str | int, list[Any]] = {}
"""What it finds for a company, by the company's id: the tests fill this in. Any other company gets `made_up`."""


class StandIn:
    name = "stand-in"

    async def articles(self, company: Company, since: date, used: Used) -> list[Any]:
        return ARTICLES[company.id] if company.id in ARTICLES else made_up(company, since)


def made_up(company: Company, since: date) -> list[dict[str, Any]]:
    """One article about a partnership, the same one again under a tracking address, and one about a namesake."""
    partnership = {
        "title": f"[Made up] {company.name} signs a distribution partnership",
        "url": "https://news.invalid/made-up/partnership",
        "published": since.isoformat(),
        "snippet": f"A made-up article from the stand-in news source: {company.name} and a retailer say they will "
        "sell each other's plans from next quarter.",
    }
    namesake = {
        "title": f"[Made up] Bakery called {company.name} wins a local award",
        "url": "https://news.invalid/made-up/namesake",
        "published": since.isoformat(),
        "snippet": f"A made-up article from the stand-in news source: a family bakery that happens to be called "
        f"{company.name} has the best rye bread in town.",
    }
    return [partnership, partnership | {"url": partnership["url"] + "?utm_source=newsletter"}, namesake]
