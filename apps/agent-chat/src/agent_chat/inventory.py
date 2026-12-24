"""What Security reviews: every loaded agent, what it may reach and as whom. Names environment variables, never their
values."""

from typing import Any

from . import manifests, prompts, settings
from .manifests import Agent, DomainAgent, EntryPoint


def listing() -> list[dict[str, Any]]:
    current = prompts.current()
    return [_entry(agent, current) for agent in manifests.agents()]


def _entry(agent: Agent, current: dict[str, prompts.Prompt]) -> dict[str, Any]:
    domain = isinstance(agent, DomainAgent)
    prefix = agent.gateway.prefix if domain else None
    fields = ("instructions", "description")
    return {
        "id": agent.id,
        "label": agent.label,
        "ownerTeam": agent.owner_team,
        "purpose": agent.purpose,
        "kind": agent.kind,
        "enabled": agent.enabled,
        "entryPoints": agent.entry_points,
        # An external agent's model and tools are chosen where it is hosted: not known here.
        "model": agent.model or settings.optional("NEXOS_MODEL_ID") or None if domain else None,
        "toolPrefix": prefix,
        "backend": prefix.removesuffix("_") if prefix else None,
        "gatewayCredentials": {entry_point: _credential(agent, entry_point) for entry_point in agent.entry_points},
        "dataClasses": agent.data_classes,
        "promptVersions": {
            field: current[key].version for field in fields if (key := f"{agent.id}.{field}") in current
        },
        "manifest": str(agent.file),
    }


def _credential(agent: Agent, entry_point: EntryPoint) -> dict[str, str | None]:
    """What the gateway gets in turns from there (agents.py), and the variable it is made from."""
    if not isinstance(agent, DomainAgent):
        return {"mode": "own-identity", "variable": None}  # the hosted agent's, at nexos.ai
    if entry_point == "tool_api":
        return {"mode": "service-key", "variable": "API_GATEWAY_KEYS"}  # the calling program's own
    if settings.names_the_person():
        return {"mode": "person-assertion", "variable": "MCP_ASSERTION_KEY"}
    return {"mode": "service-key", "variable": agent.gateway.key_env}
