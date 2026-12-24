"""What Security reviews: the orchestrator and every loaded agent, what each may reach and as whom; and every registered
workflow, what it runs as and who may start it. Names environment variables, never their values."""

from typing import Any, get_args

from ..core import settings
from . import manifests, prompts
from . import workflows as runner
from .manifests import Agent, DomainAgent, EntryPoint


def listing() -> list[dict[str, Any]]:
    current = prompts.current()
    return [_orchestrator(current), *(_entry(agent, current) for agent in manifests.agents())]


def _orchestrator(current: dict[str, prompts.Prompt]) -> dict[str, Any]:
    """With the same fields as the agents. It is part of the platform, so there is no file to say the rest."""
    return {
        "id": "orchestrator",
        "label": "Orchestrator",
        "ownerTeam": None,
        "purpose": "Routes each question to the agents and writes the reply.",
        "kind": "orchestrator",
        "enabled": True,
        "entryPoints": list(get_args(EntryPoint)),
        "model": _platform_model(),
        "tools": "No gateway tools: it can only call the agents.",
        "toolPrefix": None,
        "backend": None,
        "gatewayCredentials": {},
        "dataClasses": [],
        "promptVersions": {"instructions": current["orchestrator.instructions"].version},
        "manifest": None,
    }


def _platform_model() -> str | None:
    return settings.optional("NEXOS_MODEL_ID") or None


def _entry(agent: Agent, current: dict[str, prompts.Prompt]) -> dict[str, Any]:
    domain = isinstance(agent, DomainAgent)
    prefix = agent.gateway.tool_prefix if domain else None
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
        "model": agent.model or _platform_model() if domain else None,
        "tools": f"Every gateway tool whose name starts with {prefix} and that the gateway grants whoever asks."
        if domain
        else "Chosen where the agent is hosted: not known here.",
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
    """What the gateway gets in turns from there (gateways/mcp.py), and the variable it is made from."""
    if not isinstance(agent, DomainAgent):
        return {"mode": "own-identity", "variable": None}  # the hosted agent's, at nexos.ai
    if entry_point == "tool_api":
        return {"mode": "service-key", "variable": "API_GATEWAY_KEYS"}  # the calling program's own
    if settings.names_the_person():
        return {"mode": "person-assertion", "variable": "MCP_ASSERTION_KEY"}
    return {"mode": "service-key", "variable": agent.gateway.key_env}


def workflows() -> list[dict[str, Any]]:
    """Every registered workflow, in the order of their names."""
    return [_workflow(workflow) for workflow in runner.registered()]


def _workflow(workflow: runner.Workflow) -> dict[str, Any]:
    service = workflow.service_identity
    return {
        "name": workflow.name,
        "version": workflow.version,
        "steps": [step.name for step in workflow.steps],
        # What every run of it runs as, and the variable that has its gateway key. None: a run runs as its starter.
        "serviceIdentity": {"name": service.name, "variable": service.key_env} if service else None,
        "mayStart": {
            "admins": True,  # any of them, any workflow
            "people": sorted(email.lower() for email in workflow.allowed_people),
            "apiKeys": sorted(workflow.allowed_api_keys),
        },
    }
