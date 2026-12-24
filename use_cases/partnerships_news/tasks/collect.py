"""Step 1: ask the news source for recent articles about each company."""

from datetime import UTC, date, datetime, timedelta
from itertools import islice
from typing import Any

from agent_chat.run import StepContext

from .. import checks, parameters, sources
from ..asking import REFUSED
from ..parameters import Company
from ..sources import NewsSource

MAX_PER_COMPANY = 5
"""Articles kept for one company: the first ones the source gave that pass the check."""
RECENT_DAYS = 7
"""How far back "recent" goes when the run names no `since`."""


async def collect(context: StepContext) -> dict[str, Any]:
    """`{source, since, articles: [{company_id, title, url, published, snippet}], not_searched: [company_id]}`. The
    parameters are checked here, in the first step: a run with wrong ones, or without a configured source, fails at once
    and says why. `since` is the first attempt's in every later one, as the articles kept from it are.

    A company whose search gave nothing to read, or was refused, is put in `not_searched`, so that it does not fail the
    run for the others. When every search was refused it is the service that fails, and so does the step."""
    asked = parameters.read(context.parameters)
    source = sources.configured()
    since = date.fromisoformat(await context.once("since", lambda: _since(asked.since)))

    articles: list[dict[str, Any]] = []
    not_searched: list[str | int] = []
    refusals: list[Exception] = []
    for number, company in enumerate(asked.companies):
        # Kept per company: when one search fails, the next attempt does not repeat those before it.
        try:
            found = await context.once(
                f"company-{number}", lambda company=company: _search(context, source, company, since)
            )
        except REFUSED as error:
            refusals.append(error)
            found = None
        if found is None:
            not_searched.append(company.id)
        else:
            articles += [{"company_id": company.id, **article} for article in found]
    if len(refusals) == len(asked.companies):
        raise refusals[-1]
    return {"source": source.name, "since": since.isoformat(), "articles": articles, "not_searched": not_searched}


async def _since(since: date | None) -> str:
    return (since or datetime.now(UTC).date() - timedelta(days=RECENT_DAYS)).isoformat()


async def _search(
    context: StepContext, source: NewsSource, company: Company, since: date
) -> list[dict[str, Any]] | None:
    """None when the source's answer could not be read."""
    try:
        found = await source.articles(company, since, context.add_usage)
    except checks.Malformed:
        return None
    usable = (checked for item in found if (checked := checks.article(item, since)))
    return list(islice(usable, MAX_PER_COMPANY))
