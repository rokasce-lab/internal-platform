"""All configuration comes from environment variables (.env.example has the list), read when they are used."""

import os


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
