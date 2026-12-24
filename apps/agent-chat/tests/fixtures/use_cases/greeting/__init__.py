"""A use case as the server finds one: a package that registers its workflow as it is imported, and imports nothing of
the platform but what `agent_chat.run` names. The tests' stand-in for a folder in the repo's use_cases/."""

from agent_chat.run import Step, Workflow, register

from .steps import greet

register(Workflow("greeting", "1", (Step("greet", greet),)))
