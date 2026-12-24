"""Who is asking, who started a run and what it runs as, and which service account key the MCP gateway gets for them
when it isn't told who the person is."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from ..core import settings
from . import auth

if TYPE_CHECKING:  # named in a signature only: this layer imports nothing from `run`
    from ..run.manifests import DomainAgent


class NoDataAccess(Exception):
    """Whoever asked may not use the agents, or a run has no credential for the gateway. Ends the turn or the step: the
    model could only guess at an answer, and no other credential is tried."""


@dataclass(frozen=True)
class StartedBy:
    """Who or what started a run. Recorded on the run, and what decides whether it may be started and read."""

    kind: Literal["person", "api_key", "schedule"]
    name: str  # the person's email, the API key's name in API_KEYS, or the name of the workflow whose schedule it is
    subject: str | None = None  # the sign-in provider's id for the person


@dataclass(frozen=True)
class ServiceIdentity:
    """What a workflow's runs run as, whoever starts them, when the workflow declares one: an account of the workflow's
    own at the MCP gateway, which grants it only that workflow's tools. Names the variable with its key, never the
    key."""

    name: str  # as the gateway's owners know it, such as partnerships-news
    key_env: str  # the environment variable with its gateway key

    def __post_init__(self) -> None:
        # Repeats neither value: one may be a key pasted in the wrong place.
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", self.name) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", self.key_env):
            raise ValueError(
                "A service identity needs a name like partnerships-news, and the name of the environment variable with "
                "its gateway key, in capitals: not the key itself."
            )


@dataclass(frozen=True)
class RunsAs:
    """Whose rights a run has: its starter's, or its workflow's service identity's."""

    kind: Literal["person", "api_key", "service"]
    name: str  # the person's email, the API key's name in API_KEYS, or the service identity's name
    subject: str | None = None  # the sign-in provider's id for the person
    key_env: str | None = None  # a service identity's: the variable with its gateway key. Not part of the run's record


type Asker = auth.User | auth.ApiCaller
"""Whoever a chat turn is for."""


def _gateway_key(asker: Asker | RunsAs, agent: DomainAgent | None = None) -> str:
    """The service account key the MCP gateway is shown when it isn't told who a person is, by who is asking or what a
    run runs as: a workflow's service identity its own, a program its own, and a person in a chat turn the agent's.
    Never another's instead. Whoever calls this sends the key to the gateway and nowhere else: not to a log, a trace or
    an error message."""
    if isinstance(asker, RunsAs) and asker.kind == "service":
        if asker.key_env and (key := settings.optional(asker.key_env)):
            return key
        variable = asker.key_env or "its workflow names no variable"
        raise NoDataAccess(f'The service identity "{asker.name}" has no gateway key configured ({variable}).')
    if isinstance(asker, auth.ApiCaller) or (isinstance(asker, RunsAs) and asker.kind == "api_key"):
        if key := settings.pairs("API_GATEWAY_KEYS").get(asker.name):
            return key
        raise NoDataAccess(f'The API key "{asker.name}" has no data access configured (API_GATEWAY_KEYS).')
    if isinstance(asker, RunsAs):
        # No agent's key, which is everyone's: naming the person to the gateway from a workflow isn't built.
        raise NoDataAccess(
            "A workflow run that runs as a person has no credential for the MCP gateway: its workflow needs a service "
            "identity."
        )
    if not agent:
        raise RuntimeError("A person's gateway key is an agent's: no agent was named.")
    if key := settings.optional(agent.gateway.key_env):
        return key
    raise RuntimeError(f"No MCP gateway service account is configured for the {agent.label}.")
