"""The numbers that tune what a run delivers, in tuning.yaml beside this file: read and checked by the platform when the
server starts, and given to a step as the run's copy (`context.settings["tuning"]`)."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from agent_chat.run import Settings


class Tuning(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    keep_score: int = Field(ge=0, le=100)
    """Events that score this or more are kept (tasks/deliver.py)."""
    articles_per_company: int = Field(ge=1, le=5)
    """Articles kept for one company (tasks/collect.py). At most 5, with at most 25 companies (parameters.py) and the
    limits on every text in them (checks/), so that each step's result stays within what a run stores."""
    days_back: int = Field(ge=1, le=365)
    """How far back "recent" goes when the run names no `since` (tasks/collect.py)."""


TUNING = Settings("tuning", Path(__file__).with_name("tuning.yaml"), Tuning)
