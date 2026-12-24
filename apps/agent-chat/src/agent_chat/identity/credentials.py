"""Who is asking, and which service account key the MCP gateway gets for them when it isn't told who the person is."""

from typing import TYPE_CHECKING

from ..core import settings
from . import auth

if TYPE_CHECKING:  # named in a signature only: this layer imports nothing from `run`
    from ..run.manifests import DomainAgent


class NoDataAccess(Exception):
    """Whoever asked may not use the agents. Ends the turn: the model could only guess at an answer."""


type Asker = auth.User | auth.ApiCaller


def _gateway_key(asker: Asker, agent: DomainAgent) -> str:
    """The service account key the agent shows the MCP gateway when it doesn't name a person, by who is asking: a program
    its own, never the agent's."""
    if isinstance(asker, auth.ApiCaller):
        if key := settings.pairs("API_GATEWAY_KEYS").get(asker.name):
            return key
        raise NoDataAccess(f'The API key "{asker.name}" has no data access configured (API_GATEWAY_KEYS).')
    if key := settings.optional(agent.gateway.key_env):
        return key
    raise RuntimeError(f"No MCP gateway service account is configured for the {agent.label}.")
