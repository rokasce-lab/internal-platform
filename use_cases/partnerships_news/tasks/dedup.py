"""Step 2: drop the articles that this run has already, for the same company."""

import re
import unicodedata
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from agent_chat.run import StepContext

TRACKING = re.compile(r"utm_.*|fbclid|gclid|msclkid|mc_cid|mc_eid|ref|source|cmpid", re.IGNORECASE)
"""Parts of an address that say where a reader came from, not which article it is."""


async def dedup(context: StepContext) -> dict[str, Any]:
    """`{articles, duplicates}`: the first of every article, and how many were dropped. Two are the same when they
    are for the same company and have the same address or the same title, both compared loosely. The same article
    for two companies stays twice: whether it is about a company is asked for each. Only this run is looked at:
    what an earlier run delivered is not remembered."""
    seen: set[tuple[Any, str, str]] = set()
    kept: list[dict[str, Any]] = []
    collected = context.results["collect"]["articles"]
    for article in collected:
        who = article["company_id"]
        marks = {(who, "url", same_address(article["url"])), (who, "title", same_title(article["title"]))}
        if not marks & seen:
            kept.append(article)
        seen |= marks
    return {"articles": kept, "duplicates": len(collected) - len(kept)}


def same_address(url: str) -> str:
    """Equal for addresses of the same article: without http or https, `www.`, tracking parameters, the fragment and
    a last slash, with the rest of the query in a fixed order and the host in lower case."""
    address = urlsplit(url.strip())
    host = (address.hostname or "").removeprefix("www.")
    if address.port and address.port not in (80, 443):
        host += f":{address.port}"
    query = sorted(pair for pair in parse_qsl(address.query, keep_blank_values=True) if not TRACKING.fullmatch(pair[0]))
    return host + address.path.rstrip("/") + ("?" + urlencode(query) if query else "")


def same_title(title: str) -> str:
    """Equal for titles that differ only in case, punctuation, accents' encoding and spacing."""
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", title).casefold())
    return " ".join(words)
