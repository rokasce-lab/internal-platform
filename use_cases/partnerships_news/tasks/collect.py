"""Step 1: ask the news source for recent articles about each company."""

import logging
from datetime import UTC, date, datetime, timedelta
from itertools import islice
from typing import Any

from agent_chat.run import StepContext

from .. import checks, parameters, sources
from ..asking import NoAnswer
from ..parameters import Company
from ..sources import NewsSource
from ..tuning import Tuning

log = logging.getLogger("uvicorn.error")


async def collect(context: StepContext) -> dict[str, Any]:
    """`{source, since, articles: [{company_id, title, url, published, snippet}], not_searched: [company_id]}`. The
    parameters are checked here, in the first step: a run with wrong ones, or without a configured source, fails at once
    and says why. Without a `since`, it is `days_back` (tuning.yaml) before today, and for each company the first
    `articles_per_company` that pass the check are kept. `since` is the first attempt's in every later one, as the
    articles kept from it are.

    A company whose search gave nothing to read, or was refused, is put in `not_searched`: that does not fail the
    run."""
    asked = parameters.read(context.parameters)
    source = sources.configured()
    tuning: Tuning = context.settings["tuning"]
    since = date.fromisoformat(await context.once("since", lambda: _since(asked.since, tuning.days_back)))

    articles: list[dict[str, Any]] = []
    not_searched: list[str | int] = []
    for number, company in enumerate(asked.companies):
        # Kept per company: when one search fails, the next attempt does not repeat those before it.
        found = await context.once(
            f"company-{number}",
            lambda company=company: _search(context, source, company, since, tuning.articles_per_company),
        )
        if found is None:
            not_searched.append(company.id)
        else:
            articles += [{"company_id": company.id, **article} for article in found]
    return {"source": source.name, "since": since.isoformat(), "articles": articles, "not_searched": not_searched}


async def _since(since: date | None, days_back: int) -> str:
    return (since or datetime.now(UTC).date() - timedelta(days=days_back)).isoformat()


async def _search(
    context: StepContext, source: NewsSource, company: Company, since: date, most: int
) -> list[dict[str, Any]] | None:
    """None when the source has no answer for this company: the log says why."""
    try:
        found = await source.articles(company, since, context.add_usage)
    except NoAnswer as error:
        log.warning("Run %s: company %r was not searched: %r", context.run_id, company.id, str(error))
        return None
    usable = (checked for item in found if (checked := checks.article(item, since)))
    return list(islice(usable, most))
