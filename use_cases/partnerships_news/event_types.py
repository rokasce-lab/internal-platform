"""The event types, read from event_types.yaml beside this file when the use case is imported: a broken list stops the
server, as a broken agent's file does."""

from pathlib import Path

import yaml

FILE = Path(__file__).with_name("event_types.yaml")


def _read() -> dict[str, str]:
    listed = yaml.safe_load(FILE.read_text(encoding="utf-8"))
    types: dict[str, str] = {}
    for entry in listed if isinstance(listed, list) else [None]:
        if not isinstance(entry, dict) or set(entry) != {"id", "description"}:
            raise ValueError(f"{FILE.name} must be a list of entries with an id and a description, not {entry!r}.")
        id, description = str(entry["id"]).strip(), str(entry["description"]).strip()
        if not id or not description or id in types:
            raise ValueError(f"{FILE.name}: every entry needs a description and an id of its own, not {entry!r}.")
        types[id] = description
    return types


EVENT_TYPES = _read()
"""What each event type means, by its id, in the file's order."""
