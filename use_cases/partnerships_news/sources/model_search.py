"""The real source: a model at the platform's model gateway that searches the web is asked for the news, and answers in
the JSON shape below. The call goes through the platform's client, with the platform's key."""

from datetime import date
from typing import Any

from agent_chat.gateways import complete

from ..checks import Malformed, as_object
from ..parameters import Company
from .source import Used

ASKED_FOR = 8
"""Articles per company. The collect step keeps fewer (tasks/collect.py), as some won't pass its check."""

INSTRUCTIONS = """You find recent news about one company by searching the web.

Search for news articles about the company that were published on or after the date given. Leave out the company's own
pages, job adverts, stock tickers and anything you did not find by searching. Give at most {asked_for} articles, the
newest first, and never an address you did not see in a search result.

Reply with only a JSON object in this shape, and nothing else:
{{"articles": [{{"title": "the headline", "url": "https://...", "published": "YYYY-MM-DD", "snippet": "two or three \
sentences of what the article says"}}]}}
Use null for a `published` date that you can't tell. When you find nothing, reply {{"articles": []}}."""


class ModelSearch:
    name = "model-search"

    def __init__(self, model: str) -> None:
        self.model = model

    async def articles(self, company: Company, since: date, used: Used) -> list[Any]:
        about = [f"Company: {company.name}"]
        if company.aliases:
            about.append(f"Also known as: {', '.join(company.aliases)}")
        if company.domain:
            about.append(f"Website: {company.domain}")
        about.append(f"Published on or after: {since.isoformat()}")
        messages = [
            {"role": "system", "content": INSTRUCTIONS.format(asked_for=ASKED_FOR)},
            {"role": "user", "content": "\n".join(about)},
        ]
        reply = await complete(messages, self.model)
        used(reply.input_tokens, reply.output_tokens)
        try:
            found = as_object(reply.text).get("articles")
            if not isinstance(found, list):
                raise Malformed('The reply has no "articles" list.')
        except Malformed as error:
            raise ValueError(f"The search for {company.name} gave no articles to read. {error}") from None
        return found
