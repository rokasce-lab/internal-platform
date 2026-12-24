"""Where the articles come from. A source is asked once per company; which one a run uses is the setting
PARTNERSHIPS_NEWS_SOURCE."""

from agent_chat.run import GiveUp

from .. import config
from .model_search import ModelSearch
from .source import NewsSource, Used

__all__ = ["ModelSearch", "NewsSource", "Used", "configured"]


def configured() -> NewsSource:
    """The source that the settings name. GiveUp when they name none: there is no default, so that a run never
    searches with a model that nobody chose."""
    match config.source():
        case "model-search":
            if model := config.search_model():
                return ModelSearch(model)
            raise GiveUp(
                "The model-search source needs PARTNERSHIPS_NEWS_SEARCH_MODEL: a model at the gateway that searches "
                "the web."
            )
        case "":
            raise GiveUp(
                "No news source is configured: set PARTNERSHIPS_NEWS_SOURCE to model-search, with "
                "PARTNERSHIPS_NEWS_SEARCH_MODEL."
            )
        case other:
            raise GiveUp(f'PARTNERSHIPS_NEWS_SOURCE must be "model-search", not "{other}".')
