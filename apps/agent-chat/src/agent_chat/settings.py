"""All configuration comes from environment variables (.env.example has the list), read when they are used."""

import os
from dataclasses import dataclass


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
