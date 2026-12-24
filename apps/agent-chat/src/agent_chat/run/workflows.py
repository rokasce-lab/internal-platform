"""Fixed jobs of several steps, recorded in the database (`runs` and `steps`) as they go.

A workflow is an ordered list of named async functions. Each gets the run's parameters and the results of the steps before
it, and returns something JSON can hold. What a step returned is stored before the next one starts, so a run that a
restart cut short goes on from its first unfinished step.

That step then runs again, and so does one that is retried: a step with an effect elsewhere (an email, a CRM record) should
send its idempotency key along, or look for the effect first. A step that does many things of one kind can have each
stored as it is done, so that only what is left is done again (StepContext.once).

A workflow can declare settings: files in its use case's folder, checked when it is registered and copied onto every run
with their version. Its steps get that copy, in every attempt and after a restart (context/workflow_settings.py).

There is no workflow engine behind this. The rest of the app uses only Workflow, Step, StepContext, GiveUp, RunsAs,
UnknownWorkflow, register, start and resume_unfinished, which is what a durable-execution library would have to provide
in its place.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from ..context.workflow_settings import Loaded, Settings, SettingsError, load
from ..core import db
from ..core.messages import clean
from ..core.tracer import error_text
from . import runs

log = logging.getLogger("uvicorn.error")

MAX_JSON = 256 * 1024
"""Characters of JSON, for a run's parameters and for each step's result."""
MAX_ERROR = 4000
MAX_INTERRUPTIONS = 3
"""A step that was cut short by this many restarts isn't tried again: it may be what brings the server down."""

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")


class GiveUp(Exception):
    """Raised by a step that would only fail again: the run fails without another attempt."""


@dataclass(frozen=True)
class RunsAs:
    """Whose rights a run has."""

    kind: Literal["person", "api_key"]
    name: str  # the person's email, or the API key's name in API_KEYS
    subject: str | None = None  # the sign-in provider's id for the person


@dataclass(frozen=True)
class StepContext:
    run_id: str
    runs_as: RunsAs
    parameters: dict[str, Any]
    results: dict[str, Any]  # of the steps before this one, by name
    idempotency_key: str  # the same in every attempt, also after a restart
    attempt: int
    settings: dict[str, Any] = field(default_factory=dict)  # the workflow's, by name, as the run's copy has them

    def add_usage(self, input_tokens: int = 0, output_tokens: int = 0) -> None:
        """Adds to the run's totals at once, so what a failed attempt used counts too."""
        db.add_usage(self.run_id, input_tokens, output_tokens)

    async def once(self, item: str, make: Callable[[], Awaitable[Any]]) -> Any:
        """For a step that does many things of one kind, such as a model call per article: what `make` returned for
        this item is stored at once, and another attempt at the step, also after a restart, gets that back instead of
        calling `make` again. The item's name must be the same in every attempt, and its result JSON like a step's.
        What `make` raises is the step's to handle: nothing is stored then."""
        key = f"{self.idempotency_key}:{item}"
        if (stored := db.step_item(key)) is None:
            stored = db.keep_step_item(key, self.run_id, _as_json(await make(), f"The result of {item}"))
        return json.loads(stored)


@dataclass(frozen=True)
class Step:
    name: str
    run: Callable[[StepContext], Awaitable[Any]]
    attempts: int = 3
    backoff_s: float = 1.0  # before the second attempt; twice as long before each later one
    timeout_s: float = 60.0  # for one attempt. It can't interrupt code that blocks without awaiting

    def __post_init__(self) -> None:
        if not NAME.fullmatch(self.name) or self.attempts < 1:
            raise ValueError(f"Step {self.name!r} needs a name like fetch-leads and at least one attempt.")


@dataclass(frozen=True)
class Workflow:
    name: str
    version: str  # to be changed with the steps: a run is only resumed by the version that started it
    steps: tuple[Step, ...]
    allowed_api_keys: tuple[str, ...] = ()  # their names in lower case: the programs that may start it
    settings: tuple[Settings, ...] = ()  # files in the use case's folder, checked when it is registered

    def __post_init__(self) -> None:
        if not NAME.fullmatch(self.name) or not self.steps:
            raise ValueError(f"Workflow {self.name!r} needs a name like lead-generation and at least one step.")
        if len({step.name for step in self.steps}) < len(self.steps):
            raise ValueError(f"Workflow {self.name} has two steps with the same name.")
        if len({source.name for source in self.settings}) < len(self.settings):
            raise ValueError(f"Workflow {self.name} has two settings with the same name.")

    def open_to(self, runs_as: RunsAs) -> bool:
        """Any person here is an admin: run_api.py lets nobody else start one, or have theirs resumed."""
        return runs_as.kind == "person" or runs_as.name in self.allowed_api_keys


class UnknownWorkflow(LookupError):
    """There is none with this name that the caller may start."""


_registered: dict[str, Workflow] = {}
_loaded: dict[str, tuple[Loaded, ...]] = {}
"""Each registered workflow's settings, as they were read and checked then: what its new runs are given."""


def register(workflow: Workflow) -> None:
    """Before the server starts, so that its interrupted runs can be resumed. Reads and checks the workflow's settings:
    a file that is missing, or a value its schema refuses, stops the server and says which file and field."""
    if _registered.get(workflow.name, workflow) is not workflow:
        raise ValueError(f"There are two workflows called {workflow.name}.")
    try:
        loaded = tuple(load(source) for source in workflow.settings)
    except SettingsError as error:
        raise SettingsError(f"Workflow {workflow.name}: {error}") from None
    if len(json.dumps([source.record() for source in loaded])) > MAX_JSON:
        raise SettingsError(f"Workflow {workflow.name}: its settings must be at most {MAX_JSON} characters of JSON.")
    _registered[workflow.name], _loaded[workflow.name] = workflow, loaded


def start(
    name: str,
    parameters: dict[str, Any],
    runs_as: RunsAs,
    trigger: Literal["api", "manual"],
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Returns the run, which goes on in the background, and whether it is new: with an idempotency key this caller has
    used for this workflow before, it is the run from then, whatever the parameters."""
    workflow = _registered.get(name)
    if not workflow or not workflow.open_to(runs_as):
        raise UnknownWorkflow(name)
    id, new = db.create_workflow_run(
        name=workflow.name,
        version=workflow.version,
        trigger=trigger,
        runs_as=(runs_as.kind, runs_as.name, runs_as.subject),
        parameters=_as_json(parameters, "The parameters"),
        context=json.dumps([source.record() for source in _loaded.get(workflow.name, ())]),
        idempotency_key=idempotency_key,
    )
    if new:
        runs.in_background(_carry_out(workflow, id))
    run = db.get_run(id)
    assert run
    return run, new


def resume_unfinished(may_run: Callable[[RunsAs], bool]) -> None:
    """When the server starts: goes on with the runs that the last process left. `may_run` says whether whoever a run is
    for still may, as access is taken away by changing a setting and restarting."""
    for run in db.unfinished_workflow_runs():
        workflow, runs_as = _registered.get(run["name"]), _runs_as(run)
        if not workflow:
            problem = f"the server restarted, and there is no workflow {run['name']} any more"
        elif workflow.version != run["version"]:
            problem = f"the server restarted with version {workflow.version} of the workflow, not {run['version']}"
        elif not workflow.open_to(runs_as) or not may_run(runs_as):
            problem = f"the server restarted, and {runs_as.name} may no longer run this workflow"
        else:
            log.info("Resuming run %s of %s", run["id"], run["name"])
            runs.in_background(_carry_out(workflow, run["id"]))
            continue
        log.warning("Not resuming run %s: %s", run["id"], problem)
        db.finish_run(run["id"], "failed", problem)


class _StepFailed(Exception):
    pass


async def _carry_out(workflow: Workflow, run_id: str) -> None:
    """Cancelled when the server stops: the run then stays "running" in the database, for the next process to resume."""
    try:
        db.start_run(run_id)
        run = db.get_run(run_id)
        assert run
        _settings(workflow, run)  # before any step: a copy that the workflow can no longer read fails the run
        results: dict[str, str] = {}
        for position, step in enumerate(workflow.steps, 1):
            results[step.name] = await _do(step, position, run, results, lambda: _settings(workflow, run))
    except _StepFailed as failure:
        db.finish_run(run_id, "failed", str(failure))
    except Exception as error:  # not a step's, so this module's or the database's
        log.exception("Run %s broke off", run_id)
        db.finish_run(run_id, "failed", error_text(error)[:MAX_ERROR])
    else:
        db.finish_run(run_id, "succeeded", None)


async def _do(
    step: Step, position: int, run: dict[str, Any], results: dict[str, str], settings: Callable[[], dict[str, Any]]
) -> str:
    """The step's result as JSON: from an earlier process if it succeeded there, else by running it."""
    earlier = [attempt for attempt in run["steps"] if attempt["name"] == step.name]
    for attempt in earlier:
        if attempt["status"] == "succeeded":
            return json.dumps(attempt["output"])
    failures = [attempt["error"] for attempt in earlier if attempt["status"] == "failed"]
    if len(earlier) - len(failures) >= MAX_INTERRUPTIONS:
        raise _StepFailed(f"{step.name}: interrupted by {MAX_INTERRUPTIONS} restarts")

    key, number = f"{run['id']}:{step.name}", len(earlier)
    given = f'{{"parameters": {json.dumps(run["parameters"])}, "results": {_object(results)}}}'
    while len(failures) < step.attempts:
        if failures:
            await asyncio.sleep(step.backoff_s * 2 ** (len(failures) - 1))
        number += 1
        checked = settings()
        id = db.insert_step(run["id"], step.name, position, number, key, _capped(given))
        # Decoded for each attempt, as are the settings: what a step changes in them reaches neither the next attempt
        # nor the next step, just as after a restart.
        context = StepContext(
            run["id"], _runs_as(run), **json.loads(given), idempotency_key=key, attempt=number, settings=checked
        )
        limit = asyncio.timeout(step.timeout_s)
        try:
            async with limit:
                result = await step.run(context)
            output = _as_json(result, "The step's result")
        except (Exception, asyncio.CancelledError) as error:
            # The server is stopping, whatever error the step made of that. Otherwise something the step waited for was
            # cancelled, which is a failure like any other.
            if (task := asyncio.current_task()) and task.cancelling():
                raise asyncio.CancelledError from error
            text = f"timed out after {step.timeout_s:g} s" if limit.expired() else error_text(error)[:MAX_ERROR]
            db.finish_step(id, "failed", None, text)
            failures.append(text)
            if isinstance(error, GiveUp):
                break
        else:
            db.finish_step(id, "succeeded", output, None)
            return output
    raise _StepFailed(f"{step.name}: {failures[-1]}")


def _settings(workflow: Workflow, run: dict[str, Any]) -> dict[str, Any]:
    """The workflow's settings as the run's copy has them, checked again: not the files as they are now, which a deploy
    may have changed since the run started."""
    copies = {source["name"]: source for source in run["context"]}
    checked: dict[str, Any] = {}
    for source in workflow.settings:
        if source.name not in copies:
            raise _StepFailed(f"The run has no copy of the settings {source.name}: it started without them.")
        try:
            checked[source.name] = source.check_copy(copies[source.name]["values"], f"The run's copy of {source.name}")
        except SettingsError as error:
            raise _StepFailed(str(error)) from None
    return checked


def _runs_as(run: dict[str, Any]) -> RunsAs:
    return RunsAs(run["runsAsKind"], run["runsAs"], run["runsAsSubject"])


def _object(members: dict[str, str]) -> str:
    """A JSON object of values that are JSON already."""
    return f"{{{', '.join(f'{json.dumps(name)}: {value}' for name, value in members.items())}}}"


def _as_json(value: Any, what: str) -> str:
    """Strict, as it is read back later: nothing is cut off or turned into text. GiveUp, as trying again won't help."""
    try:
        text = json.dumps(clean(json.loads(json.dumps(value, allow_nan=False))))
    except (TypeError, ValueError) as error:
        raise GiveUp(f"{what} can't be stored as JSON: {error}") from None
    if len(text) > MAX_JSON:
        raise GiveUp(f"{what} must be at most {MAX_JSON} characters of JSON, not {len(text)}.")
    return text


def _capped(text: str) -> str:
    """For a step's input, which is only kept to be read by people."""
    return text if len(text) <= MAX_JSON else json.dumps({"tooLargeToStore": len(text)})
