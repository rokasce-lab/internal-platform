"""What must hold before something from outside counts: an article as a source gave it, and a model's reply."""

from .articles import article
from .lengths import cut, json_length
from .replies import Malformed, as_object
from .verdicts import verdict

__all__ = ["Malformed", "article", "as_object", "cut", "json_length", "verdict"]
