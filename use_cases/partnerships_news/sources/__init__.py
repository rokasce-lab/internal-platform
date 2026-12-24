"""Where the articles come from. A source is asked once per company; which one a run uses is the setting
PARTNERSHIPS_NEWS_SOURCE."""

from agent_chat.run import GiveUp

from .. import config
from .model_search import ModelSearch
from .source import NewsSource, Used
from .stand_in import StandIn

__all__ = ["ModelSearch", "NewsSource", "StandIn", "Used", "configured"]


def configured() -> NewsSource:
    """The source that the settings name. GiveUp when they name none: there is no default, so that a run never
    passes made-up articles for news, or searches with a model that nobody chose."""
    match config.source():
        case "stand-in":
            return StandIn()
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
                "PARTNERSHIPS_NEWS_SEARCH_MODEL, or to stand-in for made-up articles."
            )
        case other:
            raise GiveUp(f'PARTNERSHIPS_NEWS_SOURCE must be "model-search" or "stand-in", not "{other}".')
