"""What a run is started with, checked: `{companies: [{id, name, aliases?, domain?}], since?, keep_score?}`."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from agent_chat.run import GiveUp

MAX_COMPANIES = 25
"""In one run. With the articles kept for each (tasks/collect.py), every step's result stays within what a run stores."""
KEEP_SCORE = 60
MAX_TEXT = 200


@dataclass(frozen=True)
class Company:
    id: str | int  # the caller's own, given back with each event
    name: str
    aliases: tuple[str, ...] = ()  # other names it goes by
    domain: str = ""  # its website, to tell it from a namesake


@dataclass(frozen=True)
class Asked:
    companies: tuple[Company, ...]
    since: date | None  # articles from this day on; None for the last week
    keep_score: int  # events scoring this or more are kept


def read(parameters: dict[str, Any]) -> Asked:
    """GiveUp says what is wrong with them: trying again would not help. A name that isn't known is refused, so that a
    misspelt `keep_score` doesn't quietly mean the default."""
    _only(parameters, {"companies", "since", "keep_score"}, "The parameters")
    listed = parameters.get("companies")
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_COMPANIES:
        raise GiveUp(f"`companies` must be a list of 1 to {MAX_COMPANIES} companies.")
    companies = tuple(_company(entry) for entry in listed)
    if len({(type(company.id), company.id) for company in companies}) < len(companies):
        raise GiveUp("Two of the `companies` have the same `id`.")

    since = parameters.get("since")
    if since is not None:
        try:
            since = date.fromisoformat(since)
        except TypeError, ValueError:
            raise GiveUp(f"`since` must be a date like 2026-12-24, not {since!r}.") from None

    keep_score = parameters.get("keep_score", KEEP_SCORE)
    if type(keep_score) is not int or not 0 <= keep_score <= 100:
        raise GiveUp(f"`keep_score` must be a whole number from 0 to 100, not {keep_score!r}.")
    return Asked(companies, since, keep_score)


def _company(entry: Any) -> Company:
    if not isinstance(entry, dict):
        raise GiveUp(f"A company must be an object with an `id` and a `name`, not {entry!r}.")
    _only(entry, {"id", "name", "aliases", "domain"}, "A company")
    id, aliases = entry.get("id"), entry.get("aliases", [])
    if type(id) is not int and not _text(id):
        raise GiveUp(f"A company's `id` must be a text or a whole number, not {id!r}.")
    if not _text(entry.get("name")):
        raise GiveUp(f"Company {id!r} needs a `name` of at most {MAX_TEXT} characters.")
    if not isinstance(aliases, list) or not all(_text(alias) for alias in aliases) or len(aliases) > 10:
        raise GiveUp(f"The `aliases` of company {id!r} must be a list of at most 10 names.")
    if "domain" in entry and not _text(entry["domain"]):
        raise GiveUp(f"The `domain` of company {id!r} must be a text like example.com.")
    return Company(
        id.strip() if isinstance(id, str) else id,
        entry["name"].strip(),
        tuple(alias.strip() for alias in aliases),
        entry.get("domain", "").strip(),
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= MAX_TEXT


def _only(given: dict[str, Any], known: set[str], what: str) -> None:
    if unknown := sorted(set(given) - known):
        raise GiveUp(f"{what} can't have {', '.join(unknown)}: only {', '.join(sorted(known))}.")
