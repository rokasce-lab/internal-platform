# Use cases

One folder per use case. A use case is a project's own work on the platform: its workflows, their steps, and whatever
those need. It adds a folder here and changes nothing in the platform, which is the server package in
[`apps/agent-chat/src/agent_chat`](../apps/agent-chat/src/agent_chat).

| Use case | What it does |
|---|---|
| [`partnerships_news`](partnerships_news/README.md) | finds news about the companies on the partnerships team's list, for the master list app to read |

[Adding a use case](../docs/adding-a-use-case.md) walks through that one as the example.

## What a use case looks like

A use case is a Python package: a folder with an `__init__.py`. The rest is up to it. For a pipeline, this split is the
one to start from, here as the first use case has it:

```
use_cases/
└── partnerships_news/
    ├── __init__.py     registers the use case's workflows
    ├── pipeline.py     the workflow: its steps, in order
    ├── tasks/          what the steps do
    ├── sources/        where the data comes from
    ├── checks/         what must hold before a result counts
    ├── tuning.yaml     settings: values that decide what a run delivers
    └── README.md       what it does, its parameters, result and settings
```

The `__init__.py` registers each workflow when it is imported:

```python
# use_cases/partnerships_news/__init__.py
from agent_chat.run import register

from .pipeline import workflow

register(workflow())
```

```python
# use_cases/partnerships_news/pipeline.py, shortened
from agent_chat.run import Step, Workflow

from .tasks.collect import collect
from .tasks.dedup import dedup


def workflow() -> Workflow:
    return Workflow("partnerships-news", "1", (Step("collect", collect), Step("dedup", dedup)))
```

```python
# use_cases/partnerships_news/tasks/dedup.py, shortened
from agent_chat.run import StepContext


async def dedup(context: StepContext) -> dict:
    collected = context.results["collect"]["articles"]  # what the step before returned
    ...
    return {"articles": kept, "duplicates": len(collected) - len(kept)}
```

What a workflow and a step can do, and what happens after a restart, is in
[the workflow runner](../docs/architecture.md#the-workflow-runner). A registered workflow is started with
`POST /api/workflows/<name>/runs`, and a program that started a run reads it, with every step's result, at
`GET /api/runs/<id>`: see [endpoints](../docs/architecture.md#endpoints).

## How the server finds it

- When the server starts, it imports every folder here that has an `__init__.py`, in the order of their names, as
  `use_cases.<folder>` ([`run/use_cases.py`](../apps/agent-chat/src/agent_chat/run/use_cases.py)). This happens before
  it resumes the workflow runs that the last process left, so a use case's interrupted runs go on.
- The folder is `USE_CASES_DIR`: `../../use_cases` from where the server is started, which is this folder for a local
  run from `apps/agent-chat`, and `/app/use_cases` in the image, which the root [`Dockerfile`](../Dockerfile) copies
  this folder to.
- A use case that can't be imported stops the server, and the log has the error. So does a workflow with a name that
  another one has already: workflow names are shared by all use cases.
- A folder without `__init__.py` is not a use case, and is left alone.
- The code is read once. A change needs a restart, and a changed list of steps needs a new `version` of the workflow:
  a run is only resumed by the version that started it.

## What a use case may import

From the platform, only what these two packages name in their `__all__`, imported from the package itself:

| Package | For | Offers today |
|---|---|---|
| `agent_chat.run` | defining and registering workflows, declaring their settings files, and what a step is given | `Workflow`, `Step`, `StepContext`, `GiveUp`, `RunsAs`, `ServiceIdentity`, `Schedule`, `Settings`, `register`. A step calls a gateway tool with its `StepContext`: `context.call_tool` |
| `agent_chat.gateways` | calling a model, and handling a gateway tool that fails | `complete`, `Completion`: one plain model call, with the platform's key. `ToolError`: what `context.call_tool` raises when the tool says it failed |

So `from agent_chat.run import Step` is fine, and `from agent_chat.run.workflows import Step` or anything from
`agent_chat.core` is not. This is a convention, checked in review: nothing stops such an import from working.

When a use case needs something that the platform doesn't offer, that is a change to the platform, reviewed on its own:
the name is added to the package's `__all__`. A use case doesn't reach into the platform's modules instead.

Everything else a use case imports is its own code (`from .tasks import ...`) or a package the server already depends
on, listed in [`pyproject.toml`](../apps/agent-chat/pyproject.toml).

## One way out

> **Use-case code never opens a connection of its own. It reaches a model with `complete` and every other system with
> `context.call_tool`, as the run's identity.**

```python
from agent_chat.gateways import ToolError
from agent_chat.run import StepContext


async def enrich(context: StepContext) -> dict:
    found = {}
    for company in context.results["collect"]["companies"]:
        try:
            found[company] = await context.call_tool("crm_lookup", {"customer": company})  # a made-up tool
        except ToolError as error:  # the tool said no to this one
            found[company] = {"skipped": str(error)}
    return found
```

So a system that a workflow needs is a **connector**: a backend behind the MCP gateway, built and run with the gateway.
It holds that system's credential, and a use case holds none. No HTTP client, database driver or SDK of another system
belongs in a use case's folder. A use case's `sources/` holds the shape of a question and of its answer, never an
address or a key.

The gateway decides what the run's identity may use and logs each call, and no credential of another system is in the
server, where every use case could read it. All of the reasons, and the recorded exception for a system that can't be
put behind the gateway in time, are in [the architecture](../docs/architecture.md#one-way-out). When a use case needs a
system that the gateway doesn't have, ask the gateway's owners for the connector, and say what a workflow needs of it:
a structured result with an output schema, tools that take a batch, and writes that are safe to repeat.

## Good to know

- **A use case runs inside the server, with all of its rights.** It is reviewed like the platform's own code. A step
  is told what its run runs as (`context.runs_as`); nothing limits what its code can reach.
- **A run runs as whoever started it, or as the workflow's service identity.** A workflow that declares one
  (`service_identity=ServiceIdentity(name, variable)`) has its own account at the MCP gateway, and every run of it runs
  as that. The run's record says who started it either way. See
  [adding a use case](../docs/adding-a-use-case.md#4-decide-who-may-start-it-and-what-it-runs-as).
- **A workflow can run by itself.** One that declares a schedule (`schedule=Schedule("0 6 * * 1", "Europe/Vilnius")`)
  is started by the server at each slot, as its service identity, which it must then have. No use case here
  has one yet; the tests' [`morning_report`](../apps/agent-chat/tests/fixtures/use_cases/morning_report/__init__.py)
  fixture does. See [schedules](../docs/architecture.md#schedules).
- **Names:** the folder's name is a Python package name, so lower-case letters, digits and `_`. A folder called `data`
  is ignored by git and left out of the image.
- **Agents are not found here yet.** A use case's agent definitions are meant to live in its folder too, but the server
  reads agents' files only from [`agents/`](../agents) (`AGENTS_DIR`). Until that is built, an agent that a use case
  needs gets its file there: see [agents](../docs/agents.md).
- **A step calls a model with `complete`** from `agent_chat.gateways`: no tools and no stream, and the step counts the
  tokens with `context.add_usage`. A use case holds no model key of its own.
- **A step calls a gateway tool with `await context.call_tool(name, arguments)`**, and gets the tool's structured
  result where it gives one, else its text. The gateway is shown the credential of what the run runs as: the
  workflow's service identity's key, or without one the gateway key of the program that started it (`API_GATEWAY_KEYS`).
  A run without a credential fails the step at once and says so, which includes every run that runs as a person, and so
  does a tool that identity isn't granted. A step
  that writes more than once makes each write inside `context.once`, so that each has an idempotency key of its own.
  How a connector uses the key, what the errors are, and what a call costs at the gateway, is under
  [the workflow runner](../docs/architecture.md#the-workflow-runner).
- **Both kinds of call are recorded** with the attempt that made them, with what was sent and what came back:
  `GET /api/runs/<id>?trace=true`, for admins and the person who started the run, not for programs. So a
  secret or personal data that a step puts into a prompt or a tool's arguments is stored until the run is deleted.
- **A step that does many things of one kind keeps each with `context.once`**, so that another attempt, also after a
  restart, does only what is left: see [after a restart](../docs/architecture.md#after-a-restart).
- **Values that decide what a run delivers are settings files** in the folder, declared on the workflow with
  `Settings` and a schema. The platform reads and checks them when the server starts, a step gets them as
  `context.settings[name]`, and each run keeps a copy with the file's hash: see
  [a workflow's settings](../docs/architecture.md#a-workflows-settings).
- **What a deployment chooses is an environment variable** with the use case's name in front, such as which programs may
  start it or which model it uses, listed in its README.
- **Tests go with the server's**, in [`apps/agent-chat/tests`](../apps/agent-chat/tests): see
  [adding a use case](../docs/adding-a-use-case.md#8-test-it-with-the-servers-tests).
- **An example that runs:** the tests have a small use case in
  [`tests/fixtures/use_cases/greeting`](../apps/agent-chat/tests/fixtures/use_cases/greeting), which the tests' server
  loads and runs.
