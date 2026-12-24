"""Every prompt an admin can edit at /admin/prompts.

The defaults are in definitions.py; edits are stored as versions (db.py) and the newest one wins. Each turn reads the
current set once at its start, so an edit applies from the next turn on, and the turn's trace says which versions it used.
"""

from dataclasses import asdict, dataclass
from typing import Any, Literal

from . import db
from .definitions import DOMAIN_AGENTS, EXTERNAL_AGENTS, ORCHESTRATOR_PROMPT

AGENTS_PLACEHOLDER = "{{agents}}"
MAX_LENGTH = 50_000

Version = int | Literal["default"]


@dataclass(frozen=True)
class Editable:
    key: str
    """Storage key: "<agent id>.<field>"."""
    agent: str
    agentLabel: str
    field: Literal["instructions", "description"]
    title: str
    help: str
    defaultText: str


@dataclass(frozen=True)
class Prompt:
    text: str
    version: Version


def _editable() -> list[Editable]:
    routing = "Description (for routing)"
    read = "What the orchestrator reads to decide when to call this agent."
    found = [
        Editable(
            "orchestrator.instructions",
            "orchestrator",
            "Orchestrator",
            "instructions",
            "System prompt",
            f"Routes questions to the agents and writes the reply. {AGENTS_PLACEHOLDER} is replaced with the agent list "
            "(ids and descriptions below); if it is missing, the list is added at the end.",
            ORCHESTRATOR_PROMPT,
        )
    ]
    for agent in DOMAIN_AGENTS:
        told = "The agent gets the orchestrator’s task as its message and the gateway tools allowed for it."
        found += [
            Editable(f"{agent.id}.description", agent.id, agent.label, "description", routing, read, agent.description),
            Editable(
                f"{agent.id}.instructions",
                agent.id,
                agent.label,
                "instructions",
                "System prompt",
                told,
                agent.instructions,
            ),
        ]
    for agent in EXTERNAL_AGENTS:
        help = f"{read} Its own prompt is managed in nexos.ai, not here."
        found.append(
            Editable(f"{agent.id}.description", agent.id, agent.label, "description", routing, help, agent.description)
        )
    return found


EDITABLE = {prompt.key: prompt for prompt in _editable()}


def current() -> dict[str, Prompt]:
    """The text and version in effect now, for every key."""
    latest = db.latest_prompt_versions()
    return {
        key: Prompt(latest[key]["text"], latest[key]["id"]) if key in latest else Prompt(prompt.defaultText, "default")
        for key, prompt in EDITABLE.items()
    }


def with_agents(template: str, roster: str) -> str:
    if AGENTS_PLACEHOLDER in template:
        return template.replace(AGENTS_PLACEHOLDER, roster)
    return f"{template.rstrip()}\n\nAgents:\n{roster}"


def listing() -> list[dict[str, Any]]:
    """For the page: each prompt, what is in effect, and its versions, newest first."""
    now = current()
    return [
        asdict(prompt) | asdict(now[key]) | {"versions": db.list_prompt_versions(key)}
        for key, prompt in EDITABLE.items()
    ]


def save(key: str, text: str, note: str, by: str) -> str:
    """Says what happened. Raises ValueError when the text can't be saved."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("Not saved: the prompt is empty.")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"Not saved: the prompt is over {MAX_LENGTH:,} characters.")
    if text == current()[key].text:
        return "No changes to save."
    id = db.insert_prompt_version(key, text, note.strip()[:300], by)
    return f"Saved as version {id}. It applies from the next turn."


def reset(key: str, by: str) -> str:
    id = db.insert_prompt_version(key, EDITABLE[key].defaultText, "reset to the default", by)
    return f"Reset to the default, saved as version {id}."


def restore(key: str, version: int, by: str) -> str:
    for old in db.list_prompt_versions(key):
        if old["id"] == version:
            id = db.insert_prompt_version(key, old["text"], f"restored version {version}", by)
            return f"Restored version {version}, saved as version {id}."
    raise ValueError(f"There is no version {version} of this prompt.")
