"""Where the articles come from. A source is asked once per company."""

from agent_chat.run import GiveUp

from .. import config
from .model_search import ModelSearch
from .source import NewsSource, Used

__all__ = ["ModelSearch", "NewsSource", "Used", "configured"]


def configured() -> NewsSource:
    """The search with the model that the setting names. GiveUp when it names none: there is no default, so that a run
    never searches with a model that nobody chose."""
    if model := config.search_model():
        return ModelSearch(model)
    raise GiveUp(
        "No news source is configured: set PARTNERSHIPS_NEWS_SEARCH_MODEL to a model at the gateway that searches the "
        "web."
    )
