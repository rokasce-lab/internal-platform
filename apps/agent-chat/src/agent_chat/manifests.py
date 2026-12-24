"""The agents the orchestrator routes to: one reviewed YAML file each, in the folder AGENTS_DIR (docs/agents.md).

They are read once, at startup. Any problem in any file stops the server, naming the file and the field, so that an agent
is never dropped or changed silently. The files name environment variables, never their values.
"""

import re
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from . import settings

EntryPoint = Literal["web_chat", "tool_api"]


class ManifestError(Exception):
    """What is wrong with the agents' files. Never repeats a value from them: it may be a secret pasted by mistake."""


def _matches(pattern: str, otherwise: str) -> AfterValidator:
    def check(value: str) -> str:
        if re.fullmatch(pattern, value, re.ASCII):
            return value
        raise ValueError(otherwise)

    return AfterValidator(check)


def _not_reserved(id: str) -> str:
    if id == "orchestrator":
        raise ValueError('"orchestrator" is the platform\'s own')
    return id


def _unique(values: list[Any]) -> list[Any]:
    if len(set(values)) < len(values):
        raise ValueError("the same value is listed twice")
    return values


PREFIX = r"[A-Za-z0-9][A-Za-z0-9._-]*_"  # the last character ends the backend's id: bq-finance_, not bq-finance2_
BAD_PREFIX = 'must be a gateway backend\'s id and "_", such as bq-finance_'

Text = Annotated[str, Field(min_length=1)]
Id = Annotated[
    str,
    _matches(r"[a-z][a-z0-9_]{0,63}", "must be lower-case letters, digits and _, starting with a letter"),
    AfterValidator(_not_reserved),
]
Prefix = Annotated[str, _matches(PREFIX, BAD_PREFIX)]


def _variable(start: str = "") -> AfterValidator:
    name = f"a name starting with {start}" if start else "a name in capitals"
    return _matches(rf"{start}[A-Z][A-Z0-9_]*", f"must be the name of an environment variable, not its value: {name}")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Gateway(_Strict):
    """How a domain agent reaches the MCP gateway."""

    key_env: Annotated[str, _variable("MCP_KEY_")]
    """The variable with its service account key (G32), for people's turns when the gateway isn't told who the person
    is."""
    tool_prefix: Prefix
    """Only gateway tools whose names start with the prefix are given to the agent."""
    tool_prefix_env: Annotated[str, _variable("MCP_TOOL_PREFIX_")] | None = None
    """A variable that replaces tool_prefix where it is set."""

    @property
    def prefix(self) -> str:
        """The one in effect."""
        return settings.optional(self.tool_prefix_env or "", self.tool_prefix)


class Http(_Strict):
    """How an external agent is called: at NEXOS_API_URL, with these."""

    agent_id_env: Annotated[str, _variable()]
    """The variable with its id in nexos.ai. The agent is off while it is empty."""
    api_key_env: Annotated[str, _variable()]


class _Agent(_Strict):
    id: Id
    """The tool name the orchestrator calls; also the page's part type `tool-<id>`."""
    label: Text
    owner_team: Text
    purpose: Text
    routing_description: Text
    """Shown to the orchestrator so it can route. Admins can override it (prompts.py)."""
    entry_points: Annotated[list[EntryPoint], Field(min_length=1), AfterValidator(_unique)]
    """Whose turns are offered the agent: people's (web_chat), programs' (tool_api)."""
    data_classes: Annotated[list[Text], Field(min_length=1)]
    _file: Path = PrivateAttr()

    @property
    def file(self) -> Path:
        return self._file


class DomainAgent(_Agent):
    """Configuration, run in-process (G5): a prompt, a gateway service account, and the gateway tools it may use, allowed
    by the backend prefix in the tool name (`<backend id>_<tool>`). Each reads its business context as files, through the
    bash tool of its gateway backend (G27)."""

    kind: Literal["domain"]
    instructions: Text
    """The default prompt. Admins can override it (prompts.py)."""
    model: Text | None = None
    """Instead of the platform's (NEXOS_MODEL_ID)."""
    gateway: Gateway

    @property
    def enabled(self) -> bool:
        return True

    def setting_problems(self) -> list[str]:
        found = []
        if "web_chat" in self.entry_points and not settings.names_the_person():
            found += _unset("gateway.key_env", self.gateway.key_env)
        # The file's own prefix was checked already, so a bad one is the variable's.
        if not re.fullmatch(PREFIX, self.gateway.prefix, re.ASCII):
            found.append(f"gateway.tool_prefix_env: the value of {self.gateway.tool_prefix_env} {BAD_PREFIX}")
        return found


def _people_only(entry_points: list[EntryPoint]) -> list[EntryPoint]:
    if "tool_api" in entry_points:
        raise ValueError("an external agent can't have tool_api: it can't carry the calling program's identity")
    return entry_points


class ExternalAgent(_Agent):
    """An agent hosted outside this app and called over HTTP (G6). It reaches the MCP gateway under its own nexos
    identity (identity gap accepted for people's turns, G14); who asked is recorded in this app's trace. Turns from the
    tool API don't get it: it can't carry the calling program's identity."""

    kind: Literal["external"]
    entry_points: Annotated[
        list[EntryPoint], Field(min_length=1), AfterValidator(_unique), AfterValidator(_people_only)
    ]
    http: Http

    @property
    def agent_id(self) -> str:
        return settings.optional(self.http.agent_id_env)

    @property
    def enabled(self) -> bool:
        return bool(self.agent_id)

    def setting_problems(self) -> list[str]:
        return _unset("http.api_key_env", self.http.api_key_env) if self.enabled else []


def _unset(field: str, variable: str) -> list[str]:
    return [] if settings.optional(variable) else [f"{field}: the environment variable {variable} is not set"]


Agent = DomainAgent | ExternalAgent
KINDS: dict[Any, type[Agent]] = {"domain": DomainAgent, "external": ExternalAgent}


def agents() -> tuple[Agent, ...]:
    """Domain agents first, each kind in the order of the file names. Read once per process: a changed file needs a
    restart."""
    return _load(settings.agents_dir().resolve())


@cache
def _load(folder: Path) -> tuple[Agent, ...]:
    files = sorted(file for file in folder.glob("*") if file.suffix in (".yaml", ".yml"))
    if not files:
        raise ManifestError(f"There are no agent files (*.yaml) in {folder}. Set AGENTS_DIR to their folder.")
    found: list[Agent] = []
    problems: list[str] = []
    for file in files:
        agent, wrong = _read(file)
        if agent:
            if other := next((other for other in found if other.id == agent.id), None):
                wrong.append(f"id: already used in {other.file.name}")
            found.append(agent)
        problems += [f"{file}: {problem}" for problem in wrong]
    if problems:
        raise ManifestError("\n".join(["The agents can't be loaded:", *problems]))
    return tuple(sorted(found, key=lambda agent: agent.kind != "domain"))


def _read(file: Path) -> tuple[Agent | None, list[str]]:
    """The agent, unless its file is malformed, and what is wrong with it."""
    try:
        content = yaml.load(file.read_bytes(), _Loader)
    except yaml.MarkedYAMLError as error:  # its own text quotes the file
        line = f"line {error.problem_mark.line + 1}: " if error.problem_mark else ""
        return None, [f"{line}not valid YAML: {error.problem}"]
    except yaml.YAMLError, ValueError:  # such as a control character, or a date that doesn't exist
        return None, ["not valid YAML: it has a character or a value that can't be read"]
    if not isinstance(content, dict):
        return None, ["must be a list of fields and their values"]
    kind = content.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return None, [f"kind: must be one of {', '.join(KINDS)}"]
    try:
        agent = KINDS[kind].model_validate(content)
    except ValidationError as error:
        return None, [_problem(detail) for detail in error.errors(include_input=False)]
    agent._file = file
    return agent, agent.setting_problems()


def _problem(detail: Any) -> str:
    said = {"extra_forbidden": "unknown field", "missing": "is required"}.get(detail["type"], detail["msg"])
    return f"{'.'.join(map(str, detail['loc']))}: {said.removeprefix('Value error, ')}"


class _Loader(yaml.SafeLoader):
    """Refuses a field written twice, of which YAML's own loader silently takes the last."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise yaml.constructor.ConstructorError(None, None, "a field is written twice", key.start_mark)
                seen.add(key.value)
        return super().construct_mapping(node, deep)
