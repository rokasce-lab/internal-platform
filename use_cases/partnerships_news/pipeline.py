"""The workflow: its steps, in order. What each does is in tasks/."""

from agent_chat.run import Step, Workflow

from . import config
from .event_types import EVENT_TYPES
from .tasks.classify import classify
from .tasks.collect import collect
from .tasks.dedup import dedup
from .tasks.deliver import deliver
from .tuning import TUNING


def workflow() -> Workflow:
    """With the API keys that may start it as the setting has them now: it is read once, when the server starts."""
    return Workflow(
        "partnerships-news",
        "1",  # to be changed with the steps or with what they hand each other
        (
            # A search per company and a model call per article take their time. Another attempt goes on where the
            # last one stopped, as both keep what they have done (StepContext.once).
            Step("collect", collect, timeout_s=600),
            Step("dedup", dedup),
            Step("classify", classify, timeout_s=900),
            Step("deliver", deliver),
        ),
        allowed_api_keys=config.allowed_api_keys(),
        settings=(TUNING, EVENT_TYPES),  # files beside this one, read by the platform: tuning.yaml, event_types.yaml
    )
