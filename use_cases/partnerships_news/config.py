"""The use case's environment variables, like the platform's, read when they are used. README.md has the list. The
values that tune what a run delivers are not here: they are in tuning.yaml and event_types.yaml."""

import os


def _setting(name: str) -> str:
    return os.environ.get(name, "").strip()


def allowed_api_keys() -> tuple[str, ...]:
    """The programs that may start the workflow, by the names of their keys in the platform's API_KEYS. None unless
    PARTNERSHIPS_NEWS_API_KEYS names them: then only an admin can start it."""
    names = (name.strip().lower() for name in _setting("PARTNERSHIPS_NEWS_API_KEYS").split(","))
    return tuple(name for name in names if name)


def search_model() -> str:
    """The model at the gateway that searches the web. Without one a run fails (sources/)."""
    return _setting("PARTNERSHIPS_NEWS_SEARCH_MODEL")
