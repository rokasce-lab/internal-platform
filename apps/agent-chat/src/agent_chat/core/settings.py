"""All configuration comes from environment variables (.env.example has the list), read when they are used."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def optional(name: str, fallback: str = "") -> str:
    return os.environ.get(name, "").strip() or fallback


def required(name: str) -> str:
    if value := optional(name):
        return value
    raise RuntimeError(f"Missing environment variable {name}")


def names(name: str) -> list[str]:
    """A comma-separated list."""
    return [part.strip() for part in optional(name).split(",") if part.strip()]


def pairs(name: str) -> dict[str, str]:
    """Comma-separated "name:value" entries, split on the first colon; names in lower case."""
    split = (entry.partition(":") for entry in names(name))
    return {key.strip().lower(): value.strip() for key, colon, value in split if key and colon}


def agents_dir() -> Path:
    """The folder with the agents' definitions (manifests.py)."""
    return Path(optional("AGENTS_DIR", "../../agents"))


def use_cases_dir() -> Path:
    """The folder with the use cases (run/use_cases.py)."""
    return Path(optional("USE_CASES_DIR", "../../use_cases"))


def nexos_api_url() -> str:
    return optional("NEXOS_API_URL", "https://api.nexos.ai/v1").rstrip("/")


@dataclass(frozen=True)
class SignIn:
    """This app's registration at the OpenID Connect provider people sign in with."""

    issuer: str  # exactly as the provider writes it, with or without the last slash
    client_id: str
    client_secret: str
    redirect_url: str  # this app's /api/login/callback, as registered at the provider


def sign_in() -> SignIn:
    return SignIn(
        issuer=required("OIDC_ISSUER"),
        client_id=required("OIDC_CLIENT_ID"),
        client_secret=required("OIDC_CLIENT_SECRET"),
        redirect_url=required("OIDC_REDIRECT_URL"),
    )


def sign_in_domain() -> str:
    """The one email domain whose people may all sign in, or ""."""
    return optional("OIDC_ALLOWED_DOMAIN").lower().removeprefix("@")


def sign_in_emails() -> set[str]:
    """The people who may sign in whatever their domain."""
    return {email.lower() for email in names("OIDC_ALLOWED_EMAILS")}


def inventory_readers() -> set[str]:
    """The people who may read the lists of agents and workflows (inventory.py) without being admins."""
    return {email.lower() for email in names("INVENTORY_READERS")}


def scheduler_on() -> bool:
    """Whether this process starts the runs of the workflows that have a schedule (run/scheduler.py). Off for a local
    run that should start nothing by itself, and for every instance beyond the first: nothing locks a slot
    between them."""
    match optional("SCHEDULER", "on"):
        case "on":
            return True
        case "off":
            return False
    raise RuntimeError('SCHEDULER must be "on" or "off".')


def names_the_person() -> bool:
    """Whether the MCP gateway is told who asked (delegation.py) instead of getting the agent's service account key."""
    match optional("MCP_GATEWAY_CREDENTIAL", "service-key"):
        case "service-key":
            return False
        case "person-assertion":
            return True
    raise RuntimeError('MCP_GATEWAY_CREDENTIAL must be "service-key" or "person-assertion".')


@dataclass(frozen=True)
class Assertion:
    """What the platform signs its assertions to the MCP gateway with."""

    issuer: str  # this platform's client id at the gateway
    audience: str  # the gateway's name for itself
    key_id: str
    key: str = field(repr=False)  # a private key, PEM


def assertion() -> Assertion:
    return Assertion(
        issuer=required("MCP_ASSERTION_ISSUER"),
        audience=required("MCP_ASSERTION_AUDIENCE"),
        key_id=required("MCP_ASSERTION_KEY_ID"),
        key=_pem("MCP_ASSERTION_KEY"),
    )


def _pem(name: str) -> str:
    """The variable has the PEM itself or the path of a file with it."""
    value = required(name)
    if value.startswith("-----BEGIN"):
        return value
    try:
        return Path(value).read_text()
    except OSError, ValueError:  # says nothing of the value: it may be a key pasted wrong
        raise RuntimeError(f"{name} is neither a PEM private key nor the path of a readable file.") from None
