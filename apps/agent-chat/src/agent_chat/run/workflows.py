"""Fixed jobs of several steps, recorded in the database (`runs` and `steps`) as they go.

A workflow is an ordered list of named async functions. Each gets the run's parameters and the results of the steps before
it, and returns something JSON can hold. What a step returned is stored before the next one starts, so a run that a
restart cut short goes on from its first unfinished step. The model and gateway tool calls that a step makes through the
platform are recorded with the attempt that made them.

That step then runs again, and so does one that is retried: a step with an effect elsewhere (an email, a CRM record)
relies on the idempotency key that StepContext.call_tool sends, or looks for the effect first. A step that does
many things of one kind can have each stored as it is done, so that only what is left is done again (StepContext.once).

A workflow can declare settings: files in its use case's folder, checked when it is registered and copied onto every run
with their version. Its steps get that copy, in every attempt and after a restart (context/workflow_settings.py).

A run records who started it and what it runs as. They are the same unless the workflow declares a service identity:
then every run of it runs as that, whoever started it (docs/identity.md).

A workflow can declare a schedule (schedule.py). The scheduler then starts its runs (scheduler.py), each started by the
schedule and running as the workflow's service identity, which it must have.

There is no workflow engine behind this. The rest of the app uses only Workflow, Step, StepContext, GiveUp, RunsAs,
StartedBy, ServiceIdentity, Schedule, UnknownWorkflow, register, registered, start, record, carry_out and
resume_unfinished, which is what a durable-execution library would have to provide in its place.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from ..context.workflow_settings import Loaded, Settings, SettingsError, load
from ..core import db, settings
from ..core.messages import clean
from ..core.tracer import error_text, first_error, step_attempt
from ..gateways import mcp
from ..identity import auth
from ..identity.credentials import NoDataAccess, RunsAs, ServiceIdentity, StartedBy
from . import manifests, runs
from .manifests import DomainAgent
from .schedule import Schedule

log = logging.getLogger("uvicorn.error")

MAX_JSON = 256 * 1024
"""Characters of JSON, for a run's parameters and for each step's result."""
MAX_ERROR = 4000
MAX_INTERRUPTIONS = 3
"""A step that was cut short by this many restarts isn't tried again: it may be what brings the server down."""

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")

_item_key: ContextVar[str | None] = ContextVar("item_key", default=None)
"""The idempotency key of the item that `once` is making, for the tool calls made for it."""


class GiveUp(Exception):
    """Raised by a step that would only fail again: the run fails without another attempt."""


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

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Calls a tool of the MCP gateway, which is how a step reaches any system but a model. The gateway is shown
        the credential of what the run runs as, and decides what that identity may use. Returns the tool's structured
        result where it gives one, else its text. The call is recorded with this attempt.

        A tool that says it failed raises ToolError (agent_chat.gateways). Whether that is about this one call or about
        the service is the step's to say: caught, the step goes on; left alone, it fails the attempt like any error, and
        so does a gateway that can't be reached. GiveUp when what the run runs as has no credential for the gateway
        (nobody else's is used instead), and when that identity is not granted the tool: another attempt can't change
        either. Each call is sent an idempotency key as `idempotencyKey` in the request's `_meta`: inside `once`, the
        item's; else the step's. So a step that writes more than once makes each write inside `once`. What a connector
        does with the key is in docs/architecture.md, "Written once" under the workflow runner."""
        try:
            return await mcp.call_tool(self.runs_as, name, arguments or {}, _item_key.get() or self.idempotency_key)
        except (NoDataAccess, mcp.NotGranted) as error:
            raise GiveUp(str(error)) from None

    async def once(self, item: str, make: Callable[[], Awaitable[Any]]) -> Any:
        """For a step that does many things of one kind, such as a model call per article: what `make` returned for
        this item is stored at once, and another attempt at the step, also after a restart, gets that back instead of
        calling `make` again. The item's name must be the same in every attempt, and its result JSON like a step's.
        What `make` raises is the step's to handle: nothing is stored then. The gateway tools that `make` calls are sent
        this item's idempotency key."""
        key = f"{self.idempotency_key}:{item}"
        if (stored := db.step_item(key)) is None:
            token = _item_key.set(key)
            try:
                made = await make()
            finally:
                _item_key.reset(token)
            stored = db.keep_step_item(key, self.run_id, _as_json(made, f"The result of {item}"))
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
    allowed_people: tuple[str, ...] = ()  # their emails: the people who may start it without being admins
    service_identity: ServiceIdentity | None = None  # what its runs run as, whoever starts them. None: as the starter
    schedule: Schedule | None = None  # when the scheduler starts a run of it. It then needs a service identity

    def __post_init__(self) -> None:
        if not NAME.fullmatch(self.name) or not self.steps:
            raise ValueError(f"Workflow {self.name!r} needs a name like lead-generation and at least one step.")
        if len({step.name for step in self.steps}) < len(self.steps):
            raise ValueError(f"Workflow {self.name} has two steps with the same name.")
        if len({source.name for source in self.settings}) < len(self.settings):
            raise ValueError(f"Workflow {self.name} has two settings with the same name.")
        if self.schedule and not self.service_identity:
            raise ValueError(
                f"Workflow {self.name} has a schedule and no service identity. Nobody starts a scheduled run, so it "
                "can't run as its starter: give the workflow a service_identity of its own."
            )
        if self.schedule:
            try:
                _as_json(self.schedule.parameters, "Its schedule's parameters")
            except GiveUp as error:
                raise ValueError(f"Workflow {self.name}: {error}") from None

    def open_to(self, started_by: StartedBy) -> bool:
        """Whether they may start it, and have a run that they started resumed: an admin any workflow, another person
        or a program only one that names them, and a schedule only the workflow that declares it."""
        if started_by.kind == "schedule":
            return self.schedule is not None and started_by.name == self.name
        if started_by.kind == "person":
            return auth.is_admin(started_by.name) or started_by.name in {email.lower() for email in self.allowed_people}
        return started_by.name in self.allowed_api_keys

    def runs_as(self, started_by: StartedBy) -> RunsAs:
        """What a run that they start runs as."""
        if service := self.service_identity:
            return RunsAs("service", service.name, key_env=service.key_env)
        assert started_by.kind != "schedule"  # a workflow with a schedule has a service identity
        return RunsAs(started_by.kind, started_by.name, started_by.subject)


class UnknownWorkflow(LookupError):
    """There is none with this name that the caller may start."""


_registered: dict[str, Workflow] = {}
_loaded: dict[str, tuple[Loaded, ...]] = {}
"""Each registered workflow's settings, as they were read and checked then: what its new runs are given."""


def register(workflow: Workflow) -> None:
    """Before the server starts, so that its interrupted runs can be resumed. Reads and checks the workflow's settings:
    a file that is missing, or a value its schema refuses, stops the server and says which file and field. So does what
    is wrong with its service identity: a key that isn't set, or one that isn't the workflow's alone. A schedule
    without a service identity has stopped it before this: no such workflow can be made."""
    if _registered.get(workflow.name, workflow) is not workflow:
        raise ValueError(f"There are two workflows called {workflow.name}.")
    if (service := workflow.service_identity) and workflow.name not in _registered:
        mine = f"The service identity {service.name} of the workflow {workflow.name}"
        others = [other.service_identity for other in _registered.values() if other.service_identity]
        if service.name in {other.name for other in others}:
            raise ValueError(f"{mine} is another workflow's too: each workflow needs its own.")
        if service.key_env in {other.key_env for other in others}:
            raise ValueError(f"{mine} names {service.key_env}, as another workflow does: no two share a gateway key.")
        if service.key_env in {a.gateway.key_env for a in manifests.agents() if isinstance(a, DomainAgent)}:
            raise ValueError(f"{mine} names {service.key_env}, which is an agent's: no two share a gateway key.")
        if not settings.optional(service.key_env):
            raise ValueError(f"{mine} has no gateway key: the environment variable {service.key_env} is not set.")
    try:
        loaded = tuple(load(source) for source in workflow.settings)
    except SettingsError as error:
        raise SettingsError(f"Workflow {workflow.name}: {error}") from None
    if len(json.dumps([source.record() for source in loaded])) > MAX_JSON:
        raise SettingsError(f"Workflow {workflow.name}: its settings must be at most {MAX_JSON} characters of JSON.")
    _registered[workflow.name], _loaded[workflow.name] = workflow, loaded


def registered() -> list[Workflow]:
    """In the order of their names."""
    return sorted(_registered.values(), key=lambda workflow: workflow.name)


def start(
    name: str,
    parameters: dict[str, Any],
    started_by: StartedBy,
    trigger: Literal["api", "manual"],
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Returns the run, which goes on in the background, and whether it is new (`record`)."""
    run, new = record(name, parameters, started_by, trigger, idempotency_key)
    if new:
        carry_out(run)
        now = db.get_run(run["id"])
        assert now
        run = now
    return run, new


def record(
    name: str,
    parameters: dict[str, Any],
    started_by: StartedBy,
    trigger: Literal["api", "manual", "schedule"],
    idempotency_key: str | None = None,
    scheduled_for: int | None = None,
    late: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Stores a run without starting on its steps: that is for `carry_out`, or for the next process if this one stops
    before. Returns the run and whether it is new: with an idempotency key this starter has used for this workflow
    before, it is the run from then, whatever the parameters. The run runs as the workflow's service identity if it
    declares one, else as its starter; who started it is recorded either way. A run that the schedule starts also
    records the slot it is for (`scheduled_for`, in milliseconds since 1970) and whether it was started `late`."""
    workflow = _registered.get(name)
    if not workflow or not workflow.open_to(started_by):
        raise UnknownWorkflow(name)
    runs_as = workflow.runs_as(started_by)
    id, new = db.create_workflow_run(
        name=workflow.name,
        version=workflow.version,
        trigger=trigger,
        started_by=(started_by.kind, started_by.name, started_by.subject),
        parameters=_as_json(parameters, "The parameters"),
        context=json.dumps([source.record() for source in _loaded.get(workflow.name, ())]),
        idempotency_key=idempotency_key,
        runs_as=(runs_as.kind, runs_as.name, runs_as.subject),
        scheduled_for=scheduled_for,
        late=late if scheduled_for is not None else None,
    )
    run = db.get_run(id)
    assert run
    return run, new


def carry_out(run: dict[str, Any]) -> None:
    """Starts on the steps of a new run, in the background. The first one begins before this returns, so never inside
    `db.together`: a run whose record is rolled back must have done nothing."""
    runs.in_background(_carry_out(_registered[run["name"]], run["id"]))


def resume_unfinished(may_run: Callable[[StartedBy], bool]) -> None:
    """When the server starts: goes on with the runs that the last process left, each as what its record says it runs
    as. `may_run` says whether whoever started a run still has the access they started it with, as access is taken away
    by changing a setting and restarting."""
    for run in db.unfinished_workflow_runs():
        workflow = _registered.get(run["name"])
        started_by = StartedBy(run["startedByKind"], run["startedBy"], run["startedBySubject"])
        if not workflow:
            problem = f"the server restarted, and there is no workflow {run['name']} any more"
        elif workflow.version != run["version"]:
            problem = f"the server restarted with version {workflow.version} of the workflow, not {run['version']}"
        elif started_by.kind == "schedule" and not workflow.open_to(started_by):
            problem = "the server restarted, and the workflow no longer has a schedule"
        elif not workflow.open_to(started_by) or not may_run(started_by):
            problem = f"the server restarted, and {started_by.name} may no longer run this workflow"
        elif gone := _no_longer_runs_as(workflow, run):
            problem = f"the server restarted, and {gone}"
        else:
            log.info("Resuming run %s of %s", run["id"], run["name"])
            runs.in_background(_carry_out(workflow, run["id"]))
            continue
        log.warning("Not resuming run %s: %s", run["id"], problem)
        db.finish_run(run["id"], "failed", problem)


def _no_longer_runs_as(workflow: Workflow, run: dict[str, Any]) -> str | None:
    """Why the run can't go on as the service identity that its record names, if it runs as one: it never goes on as
    something else."""
    if run["runsAsKind"] != "service":
        return None
    service = workflow.service_identity
    if not service or service.name != run["runsAs"]:
        return f"the workflow no longer has the service identity {run['runsAs']}"
    if not settings.optional(service.key_env):
        return f"the service identity {service.name} has no gateway key any more ({service.key_env})"
    return None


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
        runs_as = _runs_as(workflow, run)
        for position, step in enumerate(workflow.steps, 1):
            results[step.name] = await _do(step, position, run, runs_as, results, lambda: _settings(workflow, run))
    except _StepFailed as failure:
        db.finish_run(run_id, "failed", str(failure))
    except Exception as error:  # not a step's, so this module's or the database's
        log.exception("Run %s broke off", run_id)
        db.finish_run(run_id, "failed", error_text(error)[:MAX_ERROR])
    else:
        db.finish_run(run_id, "succeeded", None)


async def _do(
    step: Step,
    position: int,
    run: dict[str, Any],
    runs_as: RunsAs,
    results: dict[str, str],
    checked_settings: Callable[[], dict[str, Any]],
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
        checked = checked_settings()
        id = db.insert_step(run["id"], step.name, position, number, key, _capped(given))
        # Decoded for each attempt, as are the settings: what a step changes in them reaches neither the next attempt
        # nor the next step, just as after a restart.
        context = StepContext(
            run["id"], runs_as, **json.loads(given), idempotency_key=key, attempt=number, settings=checked
        )
        limit = asyncio.timeout(step.timeout_s)
        try:
            async with limit:
                with step_attempt(run["id"], id):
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
            if isinstance(first_error(error), GiveUp):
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


def _runs_as(workflow: Workflow, run: dict[str, Any]) -> RunsAs:
    """As the run's record says. For a service identity, with where the workflow says its key is: the record has only
    its name."""
    service = workflow.service_identity
    declared = service and (run["runsAsKind"], run["runsAs"]) == ("service", service.name)
    return RunsAs(run["runsAsKind"], run["runsAs"], run["runsAsSubject"], service.key_env if declared else None)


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
