# Use cases

One folder per use case. A use case is a project's own work on the platform: its workflows, their steps, and whatever
those need. It adds a folder here and changes nothing in the platform, which is the server package in
[`apps/agent-chat/src/agent_chat`](../apps/agent-chat/src/agent_chat).

There are no use cases yet. The server finds and loads them already, as described below.

## What a use case looks like

A use case is a Python package: a folder with an `__init__.py`. The rest is up to it. For a pipeline, this split is the
one to start from:

```
use_cases/
└── lead_generation/
    ├── __init__.py     registers the use case's workflows
    ├── pipeline.py     the workflow: its steps, in order
    ├── tasks/          what the steps do
    ├── sources/        where the data comes from
    └── checks/         what must hold before a result counts
```

The `__init__.py` registers each workflow when it is imported:

```python
# use_cases/lead_generation/__init__.py
from agent_chat.run import register

from .pipeline import LEAD_GENERATION

register(LEAD_GENERATION)
```

```python
# use_cases/lead_generation/pipeline.py
from agent_chat.run import Step, StepContext, Workflow


async def fetch(context: StepContext) -> list[str]:
    return [context.parameters["segment"]]


LEAD_GENERATION = Workflow("lead-generation", "1", (Step("fetch", fetch),))
```

What a workflow and a step can do, and what happens after a restart, is in
[the workflow runner](../docs/architecture.md#the-workflow-runner). A registered workflow is started with
`POST /api/workflows/<name>/runs`: see [endpoints](../docs/architecture.md#endpoints).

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

From the platform, only what these three packages name in their `__all__`, imported from the package itself:

| Package | For | Offers today |
|---|---|---|
| `agent_chat.run` | defining and registering workflows | `Workflow`, `Step`, `StepContext`, `GiveUp`, `RunsAs`, `register` |
| `agent_chat.gateways` | calling a model or a gateway tool | nothing yet |
| `agent_chat.connectors` | clients for systems reached directly | nothing yet |

So `from agent_chat.run import Step` is fine, and `from agent_chat.run.workflows import Step` or anything from
`agent_chat.core` is not. A test checks every file here
([`test_layers.py`](../apps/agent-chat/tests/test_layers.py)), with the server's tests.

When a use case needs something that the platform doesn't offer, that is a change to the platform, reviewed on its own:
the name is added to the package's `__all__`. A use case doesn't reach into the platform's modules instead.

Everything else a use case imports is its own code (`from .tasks import ...`) or a package the server already depends
on, listed in [`pyproject.toml`](../apps/agent-chat/pyproject.toml).

## Good to know

- **A use case runs inside the server, with all of its rights.** It is reviewed like the platform's own code. A step
  is told who its run is for (`context.runs_as`); nothing limits what its code can reach.
- **Names:** the folder's name is a Python package name, so lower-case letters, digits and `_`. A folder called `data`
  is ignored by git and left out of the image.
- **Agents are not found here yet.** A use case's agent definitions are meant to live in its folder too, but the server
  reads agents' files only from [`agents/`](../agents) (`AGENTS_DIR`). Until that is built, an agent that a use case
  needs gets its file there: see [agents](../docs/agents.md).
- **A step can't call a model or a gateway tool through the platform yet.** The gateways' clients serve the
  orchestrator's agents so far; the first use case that needs one adds what it needs to `agent_chat.gateways`.
- **An example that runs:** the tests have a small use case in
  [`tests/fixtures/use_cases/greeting`](../apps/agent-chat/tests/fixtures/use_cases/greeting), which the tests' server
  loads and runs.
