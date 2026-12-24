"""What a run is started with, checked: `{companies: [{id, name, aliases?, domain?, status?}], since?}`."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from agent_chat.run import GiveUp

from .checks import json_length

MAX_COMPANIES = 25
"""In one run. With the articles kept for each (tasks/collect.py) and the limits on every text in them (checks/), each
step's result stays within what a run stores."""
MAX_TEXT = 200
MAX_ID_JSON = 200
MAX_NAME_JSON = 400
"""The last two in characters of JSON (checks/lengths.py): an id and a name are repeated with every event."""
STATUSES = ("target", "partner", "lost_partner")
"""What a company is to the partnerships team: one it wants as a partner, one it has, or one it had."""


@dataclass(frozen=True)
class Company:
    id: str | int  # the caller's own, given back with each event
    name: str
    aliases: tuple[str, ...] = ()  # other names it goes by
    domain: str = ""  # its website, to tell it from a namesake
    status: str = "target"  # one of STATUSES


@dataclass(frozen=True)
class Asked:
    companies: tuple[Company, ...]
    since: date | None  # articles from this day on; None for the last week


def read(parameters: dict[str, Any]) -> Asked:
    """GiveUp says what is wrong with them: trying again would not help. A name that isn't known is refused, so that a
    misspelt `since` doesn't quietly mean the default."""
    _only(parameters, {"companies", "since"}, "The parameters")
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
    return Asked(companies, since)


def _company(entry: Any) -> Company:
    if not isinstance(entry, dict):
        raise GiveUp(f"A company must be an object with an `id` and a `name`, not {entry!r}.")
    _only(entry, {"id", "name", "aliases", "domain", "status"}, "A company")
    id, aliases = entry.get("id"), entry.get("aliases", [])
    if type(id) is not int and not _text(id):
        raise GiveUp(f"A company's `id` must be a text or a whole number, not {id!r}.")
    if not _text(entry.get("name")):
        raise GiveUp(f"Company {id!r} needs a `name` of at most {MAX_TEXT} characters.")
    if not isinstance(aliases, list) or not all(_text(alias) for alias in aliases) or len(aliases) > 10:
        raise GiveUp(f"The `aliases` of company {id!r} must be a list of at most 10 names.")
    if "domain" in entry and not _text(entry["domain"]):
        raise GiveUp(f"The `domain` of company {id!r} must be a text like example.com.")
    status = entry.get("status", "target")
    if status not in STATUSES:
        raise GiveUp(f"The `status` of company {id!r} must be one of {', '.join(STATUSES)}, not {status!r}.")
    company = Company(
        id.strip() if isinstance(id, str) else id,
        entry["name"].strip(),
        tuple(alias.strip() for alias in aliases),
        entry.get("domain", "").strip(),
        status,
    )
    for field, value, most in (("id", str(company.id), MAX_ID_JSON), ("name", company.name, MAX_NAME_JSON)):
        if json_length(value) > most:
            raise GiveUp(f"The `{field}` of company {id!r} must take at most {most} characters as JSON.")
    return company


def _text(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= MAX_TEXT


def _only(given: dict[str, Any], known: set[str], what: str) -> None:
    if unknown := sorted(set(given) - known):
        raise GiveUp(f"{what} can't have {', '.join(unknown)}: only {', '.join(sorted(known))}.")
