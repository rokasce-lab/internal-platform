"""The event types, in event_types.yaml beside this file: read and checked by the platform when the server starts, as
the workflow's settings, so that a broken list stops the server. A step gets the run's copy
(`context.settings["event_types"]`)."""

from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, RootModel, StringConstraints

from agent_chat.run import Settings

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class EventType(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: Text
    description: Text


def _different(types: list[EventType]) -> list[EventType]:
    ids = [type.id for type in types]
    if twice := sorted({id for id in ids if ids.count(id) > 1}):
        raise ValueError(f"every entry needs an id of its own, and {', '.join(twice)} is there more than once")
    return types


class EventTypes(RootModel[Annotated[list[EventType], AfterValidator(_different)]]):
    def by_id(self) -> dict[str, str]:
        """What each event type means, by its id, in the file's order."""
        return {type.id: type.description for type in self.root}


EVENT_TYPES = Settings("event_types", Path(__file__).with_name("event_types.yaml"), EventTypes)
