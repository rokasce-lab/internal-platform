"""Step 4: the run's result. The events worth the team's time, and what became of everything else."""

from typing import Any

from agent_chat.run import StepContext

from .. import parameters
from ..tuning import Tuning


async def deliver(context: StepContext) -> dict[str, Any]:
    """`{source, since, events, not_searched, counts}`, which is what a caller reads (README.md, "The result"). An
    event is `{company_id, company_name, event_type, score, why, title, url, published}`; the highest scores come
    first: those that score `keep_score` in tuning.yaml or more. The counts add up: collected = duplicates + off_topic
    + unclassified + low_score + kept.
    `not_searched` has the ids of the companies without a search that could be read, and its count is of companies."""
    asked = parameters.read(context.parameters)
    tuning: Tuning = context.settings["tuning"]
    names = {company.id: company.name for company in asked.companies}
    collected, deduped = context.results["collect"], context.results["dedup"]
    judged = context.results["classify"]["articles"]

    found = [article for article in judged if article["outcome"] == "event"]
    events = [
        {
            "company_id": article["company_id"],
            "company_name": names[article["company_id"]],
            "event_type": article["event_type"],
            "score": article["score"],
            "why": article["why"],
            "title": article["title"],
            "url": article["url"],
            "published": article["published"],
        }
        for article in sorted(found, key=lambda article: -article["score"])
        if article["score"] >= tuning.keep_score
    ]
    counts = {
        "collected": len(collected["articles"]),
        "duplicates": deduped["duplicates"],
        "off_topic": sum(article["outcome"] == "off_topic" for article in judged),
        "unclassified": sum(article["outcome"] == "unclassified" for article in judged),
        "low_score": len(found) - len(events),
        "kept": len(events),
        "not_searched": len(collected["not_searched"]),
    }
    return {
        "source": collected["source"],
        "since": collected["since"],
        "events": events,
        "not_searched": collected["not_searched"],
        "counts": counts,
    }
