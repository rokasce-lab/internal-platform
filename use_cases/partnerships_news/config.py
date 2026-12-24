"""The use case's settings: environment variables like the platform's, read when they are used. README.md has the
list."""

import os


def _setting(name: str) -> str:
    return os.environ.get(name, "").strip()


def allowed_api_keys() -> tuple[str, ...]:
    """The programs that may start the workflow, by the names of their keys in the platform's API_KEYS. None unless
    PARTNERSHIPS_NEWS_API_KEYS names them: then only an admin can start it."""
    names = (name.strip().lower() for name in _setting("PARTNERSHIPS_NEWS_API_KEYS").split(","))
    return tuple(name for name in names if name)


def source() -> str:
    """Where the articles come from: "model-search", "stand-in", or nothing, which fails the run (sources/)."""
    return _setting("PARTNERSHIPS_NEWS_SOURCE")


def search_model() -> str:
    """The model at the gateway that searches the web, for the "model-search" source."""
    return _setting("PARTNERSHIPS_NEWS_SEARCH_MODEL")


def model() -> str | None:
    """The model that judges the articles: the platform's own unless PARTNERSHIPS_NEWS_MODEL names another."""
    return _setting("PARTNERSHIPS_NEWS_MODEL") or None
