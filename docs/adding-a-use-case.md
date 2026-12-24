# Adding a use case

A walkthrough, with the first use case as the example:
[`use_cases/partnerships_news`](../use_cases/partnerships_news/README.md), which finds news about the companies on the
partnerships team's list. The rules a use case follows are in [`use_cases/README.md`](../use_cases/README.md); what a
workflow can do is in [the workflow runner](architecture.md#the-workflow-runner).

## The example

A program, here the partnerships master list app, starts a run with some companies and reads the events from the
finished run. In between, four steps run in the server:

```mermaid
flowchart TB
  caller["Program with an API key<br/>the master list app"]
  subgraph run["One run of the workflow partnerships-news"]
    direction TB
    collect["1 collect<br/>ask the news source for articles, per company"]
    dedup["2 dedup<br/>drop repeats, per company"]
    classify["3 classify<br/>one model call per article:<br/>about this company? event type, score, why"]
    deliver["4 deliver<br/>keep the events scoring 60 or more, count the rest"]
    collect --> dedup --> classify --> deliver
  end
  source["News source<br/>model-search"]
  model["Model gateway, nexos.ai<br/>through agent_chat.gateways.complete"]
  db[("SQLite: runs, steps, step_items")]
  caller -->|"POST /api/workflows/partnerships-news/runs"| collect
  collect --> source
  source --> model
  classify --> model
  deliver -->|"events and counts"| db
  caller -->|"GET /api/runs/&lt;id&gt;"| db
```

Every step's result is stored when the step is done, so the picture's last arrow is true of each of them: `deliver` is
only the one that a caller reads.

## The steps to take

### 1. Make the folder

One folder in `use_cases/`, with an `__init__.py`: a Python package, so its name has lower-case letters, digits and
`_`. Start from this split, and leave out what you don't need:

```
use_cases/partnerships_news/
├── __init__.py     registers the workflow
├── pipeline.py     the workflow: its steps, in order
├── tasks/          what the steps do
├── sources/        where the data comes from
├── checks/         what must hold before a result counts
├── tuning.yaml     settings: values that decide what a run delivers, with their schema in tuning.py
└── README.md       what it does, its parameters, result and settings
```

### 2. Write the steps

A step is an async function that gets a `StepContext` and returns something JSON can hold. It reads the run's
parameters and the results of the steps before it, by name:

```python
# use_cases/partnerships_news/tasks/dedup.py, shortened
async def dedup(context: StepContext) -> dict[str, Any]:
    collected = context.results["collect"]["articles"]
    ...
    return {"articles": kept, "duplicates": len(collected) - len(kept)}
```

What a step should know:

| | In the example |
|---|---|
| **It may run again**, after a failure or a restart, from its beginning. Three attempts by default | `collect` and `classify` are retried when a model call fails |
| **`GiveUp` ends the run at once**, for what another attempt can't fix | wrong parameters, and no configured news source ([`parameters.py`](../use_cases/partnerships_news/parameters.py), [`sources/__init__.py`](../use_cases/partnerships_news/sources/__init__.py)) |
| **`context.once(item, make)` keeps one part of a step**: the next attempt gets the stored result instead of doing it again | one model call per article in `classify`, one search per company in `collect` |
| **`context.add_usage(...)` counts tokens** for the run | after every model call |
| **The result is stored whole**, at most 256 Ki characters of JSON | hence 25 companies, 5 articles each, and a limit on every text, counted as JSON ([`lengths.py`](../use_cases/partnerships_news/checks/lengths.py)) |
| **Check the parameters in the first step.** The platform stores them as they come | `collect` calls `parameters.read` |

### 3. Put them in order and register

```python
# use_cases/partnerships_news/pipeline.py, shortened
def workflow() -> Workflow:
    return Workflow(
        "partnerships-news",
        "1",
        (
            Step("collect", collect, timeout_s=600),
            Step("dedup", dedup),
            Step("classify", classify, timeout_s=900),
            Step("deliver", deliver),
        ),
        allowed_api_keys=config.allowed_api_keys(),
    )
```

```python
# use_cases/partnerships_news/__init__.py
from agent_chat.run import register

from .pipeline import workflow

register(workflow())
```

The server imports the folder when it starts, which registers the workflow. Its name is shared by all use cases. Change
`version` whenever the steps change, or what they hand each other: a run is only resumed by the version that started it.

### 4. Decide who may start it, and what it runs as

An admin can start any workflow. A program can only when the workflow names its API key in `allowed_api_keys`, and a
person who is no admin only when it names their email in `allowed_people`. Take the names from a setting of your own,
empty by default, so that giving a program access is a change of configuration and not of code:

```python
# use_cases/partnerships_news/config.py, shortened
def allowed_api_keys() -> tuple[str, ...]:
    names = (name.strip().lower() for name in _setting("PARTNERSHIPS_NEWS_API_KEYS").split(","))
    return tuple(name for name in names if name)
```

The names are those of the keys in the platform's `API_KEYS`, in lower case. The setting is read when the server
starts.

A run runs as whoever started it, unless the workflow declares a service identity. Declare one when the workflow is to
reach the MCP gateway, or to run without anyone starting it by hand: every run then runs as it, whoever started it, with
that identity's rights at the gateway and nobody else's. The news workflow reaches no gateway tool and has none. This is
how one is declared:

```python
from agent_chat.run import ServiceIdentity, Step, Workflow

Workflow(
    "lead-generation",
    "1",
    (Step("fetch", fetch), Step("send", send)),
    allowed_people=("ana@example.com",),
    service_identity=ServiceIdentity("lead-generation", "LEAD_GENERATION_GATEWAY_KEY"),
)
```

The second value is the name of an environment variable of your use case, never the key. Ask the gateway's owners for
an account for the workflow, granted only the tools it needs, and put its key in that variable. Each workflow has its
own: the server doesn't start when the variable is empty, or when another workflow or an agent has the same one. Whoever
may start the workflow gets its results with the service identity's rights, so name only those who may see them. More
is in [identity](identity.md#runs).

A workflow with a service identity can also run by itself. Add a schedule: a cron expression, the timezone it is read
in, and the parameters of the runs that it starts.

```python
from agent_chat.run import Schedule

Workflow(
    ...,
    service_identity=ServiceIdentity("lead-generation", "LEAD_GENERATION_GATEWAY_KEY"),
    schedule=Schedule("0 6 * * 1", "Europe/Vilnius", {"market": "LT"}),  # Mondays at 06:00 in Vilnius
)
```

- The server starts one run for each slot, as the service identity. Without a service identity the server doesn't
  start.
- The parameters are the same in every scheduled run. What changes from run to run, such as today's list of leads,
  is for the first step to load. The news workflow has no schedule for that reason: its caller hands it the companies.
- A run may start late, or not at all: after downtime only the newest missed slot runs, however old it is, and a slot is
  skipped while the last scheduled run is still going. So a step shouldn't assume that it runs at the minute the
  schedule says, nor that every slot had its run. Scheduled runs don't overlap each other, but one that someone starts
  by hand can overlap them.
- An admin can switch the schedule off and on again without a deploy, and see what became of each slot.
- The tests have a small scheduled use case:
  [`morning_report`](../apps/agent-chat/tests/fixtures/use_cases/morning_report/__init__.py).

All of the rules are in [schedules](architecture.md#schedules).

### 5. Call a model through the platform

A use case holds no model key. It calls `complete` from `agent_chat.gateways`, which uses the platform's key and, unless
another is named, the platform's model:

```python
# use_cases/partnerships_news/asking.py, shortened
reply = await complete(messages, model)
used(reply.input_tokens, reply.output_tokens)  # the step's context.add_usage
```

Treat the reply as something from outside. The example asks for a JSON object, accepts only the fields and values it
asked for ([`checks/verdicts.py`](../use_cases/partnerships_news/checks/verdicts.py)), gives the model one more try, and
then records the article as unclassified instead of failing the run.

Any other system is reached with `await context.call_tool(name, arguments)`, a tool of the MCP gateway, and never with
a client of the use case's own: see [one way out](../use_cases/README.md#one-way-out). The example needs none: its news
source is a question to a model.

### 6. Keep the data and the settings where they can be found

- **A value or a list that decides what a run delivers is a settings file**, not a constant in code or text in a
  prompt: the score to keep, articles per company and days back are in
  [`tuning.yaml`](../use_cases/partnerships_news/tuning.yaml), and the event types in
  [`event_types.yaml`](../use_cases/partnerships_news/event_types.yaml). Declare each on the workflow with `Settings`,
  a name and a schema ([`tuning.py`](../use_cases/partnerships_news/tuning.py)), and read it in a step from
  `context.settings[name]`. The platform checks the file when the server starts and keeps a copy with each run:
  see [a workflow's settings](architecture.md#a-workflows-settings). Don't read such a file yourself, and don't call a
  folder `data`: git ignores it and the image leaves it out.
- **What a deployment chooses is an environment variable with the use case's name in front**, read in one module
  ([`config.py`](../use_cases/partnerships_news/config.py)) and listed in the use case's README and in
  [`.env.example`](../apps/agent-chat/.env.example). Leave out a default that would do something nobody chose: without
  `PARTNERSHIPS_NEWS_SEARCH_MODEL` a run fails and says which setting is missing.
- **What comes from outside sits behind an interface**, [`sources/`](../use_cases/partnerships_news/sources) in the
  example, so that the tests can put a fake in its place. The fake stays in the tests: a run never delivers made-up
  data.

### 7. Say what the result is

The run's stored output is the contract with whoever reads it. Write the shape down in the README, and how to get it. A
program starts a run and fetches it with its API key:

```
POST /api/workflows/partnerships-news/runs     202, {"runId": "...", "status": "queued"}
GET  /api/runs/<runId>                         the run, with every step's output
```

The worked example with `curl` is in
[the use case's README](../use_cases/partnerships_news/README.md#reading-the-results-from-another-app).

### 8. Test it with the server's tests

A use case's tests go in [`apps/agent-chat/tests`](../apps/agent-chat/tests), one file per use case, and run with
`uv run pytest` in `apps/agent-chat`: locally, on every pull request, and when the image is built.
[`test_partnerships_news.py`](../apps/agent-chat/tests/test_partnerships_news.py) shows the pattern:

- **Load the use case as the server does**, with `use_cases.load()` and the default `USE_CASES_DIR`. The other tests
  load the fixtures in `tests/fixtures/use_cases` instead.
- **Call nothing live.** The tests' server answers the model calls (`world.model` in
  [`standins.py`](../apps/agent-chat/tests/standins.py)), and the test file's own news source finds the articles
  that a test gives it.
- **Cover each step**, a bad reply from outside, who may start it, and a run that is cut short: `restart` from
  `test_runs.py` plays a new process.

### 9. Write it up

A `README.md` in the folder: what it does, its parameters, the result, the settings, and what was never
checked against the real thing. Add its environment variables to `.env.example`.

## When the platform lacks something

A use case changes nothing in `agent_chat`. When it needs something that the platform doesn't offer, that is a change
to the platform, reviewed on its own, and its name goes into the `__all__` of `agent_chat.run` or
`agent_chat.gateways`. A system that the MCP gateway doesn't have is no such change: it is a connector, asked of the
gateway's owners. The first use case needed four changes, which every later one now has:

| Needed for | Added to the platform |
|---|---|
| judging an article with a model | `complete` and `Completion` in `agent_chat.gateways`: one plain model call for a step |
| not judging an article twice after a restart | `StepContext.once`: a step's items, stored one by one |
| the master list app reading its results | `GET /api/runs/<id>` answers the API key that started the run |
| tunable values and the event types, checked and recorded on each run | `Settings` in `agent_chat.run`, and `StepContext.settings` |

Since then, for workflows that nobody starts: `ServiceIdentity` and `Schedule` in `agent_chat.run`.
