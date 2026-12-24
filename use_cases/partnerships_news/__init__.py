"""News about the companies on the partnerships team's list: one workflow, `partnerships-news`, that collects articles,
drops duplicates, has a model judge each one, and keeps the events worth the team's time. README.md, beside this file,
has the parameters, the result and the settings.

A simpler version of the news bot in the partnerships master list app, and the example of how a use case is added
(docs/adding-a-use-case.md)."""

from agent_chat.run import register

from .pipeline import workflow

register(workflow())
