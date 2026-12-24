"""A use case as the server finds one: a package that registers its workflow as it is imported, and imports nothing of
the platform but what `agent_chat.run` names. The tests' stand-in for a folder in the repo's use_cases/. Its workflow
has a settings file, words.yaml, which the platform reads and checks."""

from pathlib import Path

from agent_chat.run import Settings, Step, Workflow, register

from .steps import Words, greet

WORDS = Settings("words", Path(__file__).with_name("words.yaml"), Words)

register(Workflow("greeting", "1", (Step("greet", greet),), settings=(WORDS,)))
