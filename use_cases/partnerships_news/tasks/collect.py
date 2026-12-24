"""Step 1: ask the news source for recent articles about each company."""

from datetime import UTC, date, datetime, timedelta
from itertools import islice
from typing import Any

from agent_chat.run import StepContext

from .. import checks, parameters, sources
from ..parameters import Company
from ..sources import NewsSource

MAX_PER_COMPANY = 5
"""Articles kept for one company: the first ones the source gave that pass the check."""
RECENT_DAYS = 7
"""How far back "recent" goes when the run names no `since`."""


async def collect(context: StepContext) -> dict[str, Any]:
    """`{source, since, articles: [{company_id, title, url, published, snippet}]}`. The parameters are checked here,
    in the first step: a run with wrong ones, or without a configured source, fails at once and says why."""
    asked = parameters.read(context.parameters)
    source = sources.configured()
    since = asked.since or datetime.now(UTC).date() - timedelta(days=RECENT_DAYS)

    articles: list[dict[str, Any]] = []
    for number, company in enumerate(asked.companies):
        # Kept per company: when one search fails, the next attempt does not repeat those before it.
        found = await context.once(
            f"company-{number}", lambda company=company: _search(context, source, company, since)
        )
        articles += [{"company_id": company.id, **article} for article in found]
    return {"source": source.name, "since": since.isoformat(), "articles": articles}


async def _search(context: StepContext, source: NewsSource, company: Company, since: date) -> list[dict[str, Any]]:
    found = await source.articles(company, since, context.add_usage)
    usable = (checked for item in found if (checked := checks.article(item, since)))
    return list(islice(usable, MAX_PER_COMPANY))
