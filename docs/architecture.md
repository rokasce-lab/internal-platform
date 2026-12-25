# Architecture

What the server does, and what happens between a question and its answer. Who is who at each step is in
[identity.md](identity.md); settings are in [configuration.md](configuration.md); how an agent is defined is in
[agents.md](agents.md).

Why it is built this way, and what is decided but not built yet, is in [design.md](design.md).

## The parts

One Python server ([`apps/agent-chat`](../apps/agent-chat), FastAPI) does everything: it signs people in, serves the
pages, runs the agents and stores conversations and traces. The pages ([`apps/agent-chat-ui`](../apps/agent-chat-ui),
React) are static files that it serves. How the server's code is laid out is under [Layers](#layers).

```mermaid
flowchart LR
  person["Person's browser"]
  program["Program with an API key"]
  subgraph pod["agent-chat: one process, one pod"]
    web["Pages and web chat"]
    tool["Tool API"]
    orch["Orchestrator"]
    wf["Workflow runner"]
    sched["Scheduler"]
    fin["Finance agent"]
    base["Nordsec base data agent"]
    pass["Business context pass-through"]
    db[("SQLite in DATA_DIR")]
  end
  idp["OpenID Connect provider"]
  nexos["nexos.ai models"]
  apps["Apps data agent, hosted in nexos.ai"]
  gw["MCP gateway"]
  bcs["business-context-service"]
  person --> web
  program --> tool
  web -->|sign-in| idp
  web --> orch
  web --> pass
  tool --> orch
  orch --> fin
  orch --> base
  orch -->|people's turns only| apps
  orch -->|model calls| nexos
  fin --> gw
  base --> gw
  pass --> bcs
  orch -->|traces and answers| db
  program -->|starts a workflow, reads its run| wf
  sched -->|"starts the runs that are due"| wf
  wf -->|runs and steps| db
  wf -->|"a step's model calls"| nexos
  wf -->|"a step's tool calls"| gw
```

Left out to keep it readable: the domain agents call the nexos.ai models too, and their work is also traced in SQLite.

| Outside system | What it is used for | Settings |
|---|---|---|
| OpenID Connect provider | signing people in | `OIDC_*` |
| nexos.ai models | every model call, through its OpenAI-compatible API | `NEXOS_API_URL`, `NEXOS_API_KEY`, `NEXOS_MODEL_ID` |
| MCP gateway | the data tools of the domain agents, and every tool that a workflow's step calls | `MCP_*`, `API_GATEWAY_KEYS` |
| Apps data agent | an agent hosted in nexos.ai, called over HTTP | `NEXOS_APPS_AGENT_ID`, `NEXOS_AGENT_API_KEY` |
| business-context-service | a separate service, whose admin page is served here | `BUSINESS_CONTEXT_*` |

## Layers

The server's code, [`apps/agent-chat/src/agent_chat`](../apps/agent-chat/src/agent_chat), is one Python package with a
folder per layer. A project's own workflows are not in it: they go in [`use_cases/`](../use_cases/README.md) at the top
of the repo, one folder each.

```mermaid
flowchart TB
  uc["use_cases/&lt;name&gt;<br/>a project's own workflows"]
  subgraph pkg["agent_chat: the platform"]
    main["main.py<br/>puts the app together"]
    ep["entrypoints<br/>web chat, tool API, runs and workflows,<br/>sign-in, admin, the pages' files"]
    run["run<br/>agent loop, orchestrator, chat turns,<br/>workflow runner, agents' files and prompts"]
    ctx["context<br/>business-context pass-through,<br/>workflow settings"]
    gw["gateways<br/>MCP gateway client, model gateway client"]
    id["identity<br/>sign-in, sessions, API keys,<br/>what the gateway is shown"]
    core["core<br/>settings, database, traces, message format"]
  end
  main --> ep
  main --> ctx
  ep --> run
  ep --> id
  run --> gw
  run --> id
  run --> ctx
  gw --> id
  ctx --> id
  id --> core
  uc --> run
  uc --> gw
```

An arrow means "imports". Left out to keep it readable: every layer may import `core`, `entrypoints` may import
every layer below it, and `main.py` may import them all. Nothing imports upwards: `core` imports no layer, and only
`main.py` imports `entrypoints`.

| Layer | What it owns | May import |
|---|---|---|
| `entrypoints` | where requests come in: the web chat and the tool API, the run and workflow endpoints, sign-in, conversations and traces, the admin endpoints, the pages' files | every other layer |
| `run` | doing the work: the agent loop, the orchestrator and its turns, chat turns that outlive their requests, the workflow runner and its records, the scheduler that starts the workflows that have a schedule, loading the use cases, and what the agents are (files, prompts, inventory) | `core`, `identity`, `context`, `gateways` |
| `context` | the business context: the pass-through to business-context-service, route included, and the reader of a workflow's settings, which checks them and gives them a version | `core`, `identity` |
| `gateways` | every connection that a run's work makes out of the platform: the clients of the MCP gateway and of the model gateway (nexos.ai: models and the agents hosted there), the one plain model call that a workflow's step makes (`complete`), and the call of a gateway tool behind a step's `context.call_tool` | `core`, `identity` |
| `identity` | who is asking and as whom the platform acts: sign-in, sessions, the allowlists, API keys, the token naming a person, who started a run and what it runs as, a workflow's service identity, the gateway key for whoever asks or whatever a run runs as | `core` |
| `core` | what every layer uses: settings, the database, traces, the format of stored and streamed messages | no layer |

Each folder's `__init__.py` says the same: what the layer owns and what it may import. [`test_layers.py`](../apps/agent-chat/tests/test_layers.py) imports each
layer's modules in a fresh interpreter and fails when that loads a layer it may not import. Two tangles are left,
because undoing them is more than moving code:

- `identity` and `gateways` name `run`'s agent definitions in a few signatures. Those imports are for type checking
  only: the modules never load `run`.
- `run/loop.py` still opens the connection to the model gateway itself; `gateways/model.py` makes the calls on it.
  `complete`, the call for a workflow's step, opens its own.

A use case imports from the platform only what `agent_chat.run` and `agent_chat.gateways` name in their `__all__`. That
is a convention, checked in review. The server imports the use cases when it starts: see
[use_cases/](../use_cases/README.md).

### One way out

> **Use-case code never opens a connection of its own. It reaches a model with `complete` and every other system with
> `context.call_tool`, as the run's identity.**

So every system that a workflow needs is a **connector**: a backend behind the MCP gateway that holds that system's
credential. Connectors are built and run with the gateway, not in this repo. There is no `connectors` layer here: the
package of that name, which was kept empty for clients of systems reached directly, was removed when this rule was
decided (December 2026).

The platform itself reaches four things directly, each from the layer that owns it: the sign-in provider (`identity`),
the two gateways (`gateways`) and business-context-service (`context`). The one exception is the tangle above:
`run/loop.py` still opens the agents' connection to the model gateway.

Why the rule:

1. **A credential in this process is readable by every use case.** A use case is code in the server
   ([what the design trusts](security-review.md#what-the-design-trusts)). Behind the gateway a system's credential never
   enters the process: the connector holds it, and the server holds only its own keys for the two gateways.
2. **The gateway grants tools per identity and logs every call.** A direct client has neither, so each one would need
   its own access rules and its own log.
3. **A workflow without a model fits unchanged.** A gateway tool is a name and arguments; calling it needs no model.
4. **Text from outside can steer a request.** A web fetch made from this process could be pointed at whatever else the
   pod can reach. A connector that is isolated from the rest is the safer place for it.

What the rule costs: every new system needs a connector from the gateway's owners, and the gateway has to be fit for
unattended daily jobs.

**Exceptions are recorded.** A direct client is allowed only where the rule can't be met: the gateway's owners can't
deliver a connector within about two weeks of a use case needing it, the payloads are ones that MCP carries badly, such
as large files, the volume is above the gateway's limit, or a daily job would depend on a gateway that is still a
sandbox. Such a client is a change to the platform, reviewed on its own and written down here with its owner and an end
date. It is a client and nothing else, reads its address and credential from the settings, never from an argument, names
them in `.env.example` and [configuration.md](configuration.md), and is added to
[the inventory](agents.md#the-inventory) that Security reads. There are none.

### Where the modules went

The layers came from one flat package. Functions kept their names; the modules that held two layers' code were split.
The last column says what each module holds today.

| Before, in `agent_chat/` | Now | What is in it |
|---|---|---|
| `main.py` | `main.py` | the app: security headers, startup and shutdown, the routers |
| | `entrypoints/sign_in.py` | `/api/login`, its callback, `/api/logout` |
| | `entrypoints/conversations.py` | `/api/conversations` and their traces |
| | `entrypoints/admin.py` | `/api/agents`, `/api/prompts`, and since then `/api/workflows` and the switch of each schedule |
| | `entrypoints/pages.py` | `/login` and the pages' files (`UI_DIR`) |
| `chat.py` | `entrypoints/chat.py` | asking a question: the web chat's stream and the tool API |
| `run_api.py` | `entrypoints/run_api.py` | reading and deleting runs, starting a workflow |
| `oidc.py` | `identity/oidc.py` | sign-in at the OpenID Connect provider |
| `auth.py` | `identity/auth.py` | the session cookie, admins, programs' API keys |
| `delegation.py` | `identity/delegation.py` | the signed token that names the person to the MCP gateway |
| `agents.py` | `run/agents.py` | one turn (`run_turn`): the orchestrator calling the domain agents and the external one |
| | `gateways/mcp.py` | the gateway connection and the tools an agent may use there (`_gateway`, `_say_status`, `NoAccess`), request ids; since then the call of a gateway tool for a workflow's step (`call_tool`) |
| | `gateways/model.py` | the call to a hosted agent (`_call_external`); since then the plain model call for a workflow's step (`complete`) |
| | `identity/credentials.py` | `Asker`, and the gateway key for whoever asks (`_gateway_key`); since then who started a run, what it runs as, and a workflow's `ServiceIdentity` |
| `loop.py` | `run/loop.py` | one agent run (`run_agent`): model call, tool calls, repeat |
| | `gateways/model.py` | one model call (`_call_model`, `_arguments`), `Tool`, `Result` |
| | `identity/credentials.py` | `NoDataAccess` |
| `runs.py` | `run/runs.py` | chat turns that outlive their requests |
| `workflows.py` | `run/workflows.py` | the workflow runner: steps, attempts, resuming after a restart, `StepContext` |
| `manifests.py` | `run/manifests.py` | the agents' files in `agents/`: default prompts, gateway accounts, allowed tools |
| `definitions.py` | `run/definitions.py` | the orchestrator's default prompt |
| `prompts.py` | `run/prompts.py` | prompts as admins edited them at `/admin/prompts`, with their versions |
| `inventory.py` | `run/inventory.py` | the lists of agents and, since then, of workflows, for admins and `INVENTORY_READERS` |
| `business_context.py` | `context/business_context.py` | the pass-through to business-context-service |
| `settings.py` | `core/settings.py` | settings, from environment variables |
| `db.py` | `core/db.py` | SQLite: conversations, turns, runs and their steps, schedules |
| `tracer.py` | `core/tracer.py` | traces of turns, and of workflows' steps |
| `messages.py` | `core/messages.py` | the format of stored and streamed messages (the AI SDK's UI messages and stream) |
| new | `run/use_cases.py` | imports the use cases in `use_cases/` at startup (`USE_CASES_DIR`) |
| new | `context/workflow_settings.py` | reading and checking a workflow's settings files, with a version that each run records |
| new | `run/schedule.py` | what a workflow's schedule is, and when it is due |
| new | `run/scheduler.py` | the loop that starts the runs that are due |

## Entry points

**Web chat.** The page sends the newest message to `POST /api/chat`; the server has the earlier ones. The answer comes
back as a stream of server-sent events. A conversation has one running turn at a time: a second question gets `409`.

**Tool API.** A program sends `POST /api/agent` with an API key, and gets the final answer as JSON:

```
POST /api/agent
Authorization: Bearer <key from API_KEYS>
{ "message": "...", "conversationId": "optional, to continue one" }
```

| Response | Meaning |
|---|---|
| `200`, `status: "done"` | `answer` has the text |
| `200`, `status: "error"` | `error` says what went wrong |
| `202`, `status: "running"` | not done within 10 seconds: `GET` the `pollUrl` with the same key every few seconds until the status changes |

All three also have `runId`, `conversationId` and `traceUrl`. The trace page needs a signed-in admin, because the
conversation belongs to the API key and not to a person.

**Other pages.** `/debug` shows traces, `/admin/prompts` edits prompts (admins), and `/business-context/` is the admin
page of business-context-service. For the last one the server passes `/business-context/api/v1/...` on to that service
and says who is asking; the service decides what they may do.

**The lists of agents and workflows.** `GET /api/agents` answers admins and `INVENTORY_READERS` with the orchestrator
and every loaded agent, as JSON, and `GET /api/workflows` with every registered workflow: see
[the inventory](agents.md#the-inventory).

**Workflows.** `POST /api/workflows/<name>/runs` starts a fixed job of several steps, for an admin, or a person or
program that the workflow names, and `GET /api/runs/<id>` gives whoever started the run its record back with every
step's result: see [Runs and workflows](#runs-and-workflows). No page uses it yet.

**Schedules.** A workflow that declares a schedule is also started by the server's own clock, with nobody asking: see
[Schedules](#schedules). This entry point has no route, so its code is in `run`, next to the runner that it starts.

## One chat turn

```mermaid
sequenceDiagram
  actor P as Person
  participant S as Server
  participant O as Orchestrator
  participant M as nexos.ai model
  participant A as Domain agent
  participant G as MCP gateway
  participant D as SQLite
  P->>S: POST /api/chat with the question
  S->>D: store the question, start a turn
  S-->>P: open the event stream
  S->>O: run the turn in the background
  O->>M: prompt, history, one tool per agent
  M-->>O: call these agents
  par for each agent called
    O->>A: self-contained task
    A->>G: open a session, list tools
    G-->>A: tools
    loop until it answers, at most 15 model calls
      A->>M: task, tools, results so far
      M-->>A: tool calls or the final text
      A->>G: tool calls, if any
      G-->>A: results
    end
    A-->>O: final answer
  end
  O->>M: the agents' answers
  M-->>O: reply
  O-->>P: reply, streamed through the server
  S->>D: store the answer, finish the turn
```

- **The orchestrator only routes.** It has no data tools, just one tool per agent. It may make 6 model calls in a turn,
  and runs the agents it calls in one step in parallel.
- **A domain agent is configuration**, one reviewed file in [`agents/`](../agents): a prompt, a description for routing, a
  gateway key and a tool prefix. See [agents.md](agents.md). It doesn't see the conversation, only the task the
  orchestrator wrote. The orchestrator's model sees only its final answer.
- **Tools are filtered by name.** An agent gets the gateway tools whose names start with its prefix, such as
  `bq-finance_`. This keeps an agent to its domain; it is not access control, which is the gateway's job.
- **One gateway connection per agent run.** Each run opens its own session and reads its own tool list.
- **An agent with no tools isn't run.** If the gateway offers none of an agent's tools, the orchestrator is told that
  whoever asked has no access to it.
- **A failure usually stays small.** When a tool or an agent fails, the model that called it reads the error and can
  carry on. A failed model call in the orchestrator ends the turn. So does an API key without a gateway key.
- **An agent is offered only at the entry points its file lists.** The apps data agent is for people only, and only when
  `NEXOS_APPS_AGENT_ID` is set.

### Turns outlive requests

A proxy in the vibe environment cuts every request at about 15 seconds, and a turn can take minutes. So a chat turn runs
apart from the request that started it ([`runs.py`](../apps/agent-chat/src/agent_chat/run/runs.py)):

- When the stream is cut, the page reconnects to `GET /api/chat/<id>/stream` and gets the whole turn again, then what is
  new. A finished turn can be replayed for 10 minutes.
- Closing the page doesn't stop the turn. The Stop button does, with `POST /api/chat/<id>/stop`.
- What was shown before a stop or an error is kept in the conversation.

## Traces

Every turn is stored as a tree of spans, with full inputs and outputs
([`tracer.py`](../apps/agent-chat/src/agent_chat/core/tracer.py)):

```
agent: orchestrator
├── model: one span per model call (tokens, latency)
├── tool: finance                     the orchestrator calling an agent
│   └── agent: finance
│       ├── model
│       └── tool: bq-finance_run_query    a gateway call: arguments and result
└── tool: apps_data
    └── external: apps_data
```

Requests to the gateway carry the id of their span, so a trace can be joined to the gateway's usage log: see
[operations.md](operations.md#joining-a-trace-to-the-gateways-usage-log).

A workflow run is no turn, so it has no such tree. Each attempt at one of its steps has its own spans instead, side by
side: one per model call made with `complete` and one per gateway tool call made with `context.call_tool`.

```
step: classify, attempt 1
├── model: one span per call (messages, reply, tokens)
└── tool: crm_lookup                      a gateway call: arguments and result
```

They are recorded by the same rules as a turn's: full inputs and outputs, an error in place of the output when the call
failed, and never a credential. `GET /api/runs/<id>?trace=true` gives them with the run, to admins and to the person
who started it, not to programs: see [endpoints](#endpoints).

## Runs and workflows

A **run** is one piece of work that the platform did for someone: a chat turn, or a workflow. Both are rows of the same
table, `runs`, which says who started it, what it ran as, how it was started, how it ended, when, and what it used.

| | Chat turn | Workflow run |
|---|---|---|
| `kind`, `name` | `chat`, `orchestrator` | `workflow`, the workflow's name |
| `version` | empty: the trace has the version of each prompt | the workflow's |
| `trigger` | `chat` for the page, `api` for the tool API | `manual` for a person, `api` for a program, `schedule` for the workflow's schedule |
| `started_by` | whoever asked | the person or program that started it, or the workflow's schedule |
| `runs_as` | the same | the same, or the workflow's service identity if it declares one |
| `scheduled_for`, `late` | empty | for a run that the schedule started: the slot it is for, and whether it started late |
| Details | its trace, by `turn_id`. The run has the same id as the turn | its rows in `steps` |
| `context` | empty | the settings it was given: name, version and values of each source |
| After a restart | failed | resumed |

`started_by_kind` is `person`, `api_key` or `schedule`, and `started_by` the email, the key's name or the name of the
workflow whose schedule it is. `runs_as_kind` and `runs_as` say the same, except for a workflow with a service
identity: then they are `service` and its name. Who may read a run goes by who started it. See
[identity](identity.md#runs).

A chat turn is recorded as a run, but not run by the workflow runner. Its tokens are the sum of its model calls
and its calls to the apps data agent.
Turns from before this table existed have no run.

### The workflow runner

A workflow is an ordered list of named async functions
([`workflows.py`](../apps/agent-chat/src/agent_chat/run/workflows.py)). Each step gets the run's parameters and the results
of the steps before it. [`example_workflow.py`](../apps/agent-chat/tests/example_workflow.py) is a small one from
the tests. The server itself has no workflows. Each comes from a [use case](../use_cases/README.md): a folder in
`use_cases/` that the server imports when it starts, and that passes its workflows to `register`. The first one is
`partnerships-news`: see [adding a use case](adding-a-use-case.md).

An admin may start any workflow. A program may start only those that have its key's name in `allowed_api_keys`, and a
person who is no admin only those that have their email in `allowed_people`. Both are empty unless the workflow says
otherwise, and the keys' names are in lower case.

A workflow can declare a `service_identity`: a name, and the name of the environment variable with its gateway key.
Its runs then run as that, whoever started them. Without one, a run runs as whoever started it. A service identity
whose variable is not set, or that isn't the workflow's alone, stops the server when the workflow is registered: see
[identity](identity.md#runs).

```mermaid
stateDiagram-v2
  [*] --> queued: started
  queued --> running
  running --> running: next step, or another attempt
  running --> succeeded: last step done
  running --> failed: a step is out of attempts
  running --> resuming: server restarts
  resuming --> running: from the first unfinished step
  resuming --> failed: may not go on
  succeeded --> [*]
  failed --> [*]
```

`resuming` is only in this picture: in the table the run stays `running`.

- **Every attempt is a row in `steps`**, with its input, output, error and times.
- **Attempts, waiting time and time limit are set per step.** By default a step gets 3 attempts of 60 seconds each, with
  1 second before the second attempt and 2 before the third. A step that raises `GiveUp` isn't tried again.
- **Results are stored whole or not at all.** A step's result must be JSON of at most 256 Ki characters; anything else
  fails the step without another attempt. The same limit goes for the parameters. A step's recorded input is only for
  reading, so one over the limit is left out.
- **Starting twice is safe with an idempotency key.** The same caller, workflow and key give the run that exists
  already, also when it has failed or the parameters differ. Without a key, every request starts a new run. Every
  caller has its own keys, also when all runs of the workflow run as one service identity.
- **A step calls a model with `complete`** from `agent_chat.gateways`: one call with the platform's key, without tools
  or stream. The step adds the tokens to the run with `context.add_usage`.
- **A step calls a gateway tool with `await context.call_tool(name, arguments)`**, which is how it reaches any system
  but a model: see [one way out](#one-way-out). It gets the tool's structured result where the tool gives one, else its
  text. The result is not checked against the tool's output schema: the step checks what it needs.
  - *As whom:* the gateway is shown the credential of what the run runs as: the service identity's key, or for a run
    that runs as a program, that program's in `API_GATEWAY_KEYS`. A run without one, such as one that runs as a person,
    fails that step at once and says so. No other identity's key is used instead: see
    [identity.md](identity.md#in-a-workflows-step). A tool that the gateway doesn't list for that identity, and a
    gateway that refuses it (`403`), also fail the step at once (`GiveUp`), with a message that says the identity is
    not granted the tool: another attempt would be refused too.
  - *Written once:* every call carries an idempotency key as `idempotencyKey` in the MCP request's `_meta`, the same
    in every attempt and after a restart: inside `context.once`, the item's (the step's key and the item's name);
    else the step's. The contract: a connector that writes keeps each key, for each tool, in one of three states:
    1. no call with it has written: a call is a fresh try;
    2. a call with it is still under way: a second call doesn't start another write, it waits for the first call's
       outcome or fails so that it can be tried again later;
    3. a call with it has written: the connector doesn't write again and answers with the first call's result.

    A call that failed without writing returns the key to state 1. So a retried write succeeds without being repeated.
    State 2 matters as a step's time limit (60 s by default) can be shorter than the gateway's wait for a backend: the
    next attempt may come while the first write is still going on. A step that writes more than once makes each write
    inside `context.once`.
  - *When it fails:* a tool that says it failed raises `ToolError` from `agent_chat.gateways`, which the step may catch
    and go on. Whether the failure is about one item or about the whole service is the step's to say. Any other error,
    such as a gateway that is down, is raised as the client raises it. Left alone, each fails the attempt, which is
    tried again like any other.
  - *What it costs:* each call opens its own gateway session, so it is a handshake, the tool list, the call and a
    goodbye: six requests against the gateway's limit per key. A step may make calls at once from several tasks.
- **Both kinds of call are recorded** as spans of the attempt that made them: see [traces](#traces).
- **A step gets the workflow's settings** as `context.settings[name]`: the run's copy, checked again for each
  attempt. See [a workflow's settings](#a-workflows-settings).
- **A step can keep its parts one by one.** `await context.once(item, make)` stores what `make` returned for this item
  in `step_items`, under the step's idempotency key and the item's name. Another attempt at the step gets the stored
  result instead of calling `make` again. It is for a step that does many things of one kind, such as a model call per
  article. The item's result is JSON with the same limit as a step's, and an item that raises is not stored.

### A workflow's settings

Some values decide what a workflow delivers: the score at which an event is kept, how far back to look, a list of event
types. They are a workflow's settings, not its parameters: the caller doesn't choose them, the use case's owners do.

A use case keeps each source in a file in its folder (YAML, or JSON), and declares it on the workflow with a name and a
schema ([`workflow_settings.py`](../apps/agent-chat/src/agent_chat/context/workflow_settings.py)):

```python
TUNING = Settings("tuning", Path(__file__).with_name("tuning.yaml"), Tuning)  # name, file, schema
Workflow("partnerships-news", "1", steps, settings=(TUNING, EVENT_TYPES))
```

- **They are checked when the server starts.** `register` reads every source and checks it against its schema: any type
  that pydantic checks, such as a model or `list[...]`. A file that is missing or isn't YAML, or a value that the
  schema refuses, stops the server with the workflow, the file and the field: `Workflow partnerships-news:
  .../tuning.yaml: keep_score: Input should be less than or equal to 100`.
- **Each run keeps a copy.** When a run is created, the checked values of every source and their version, the SHA-256
  of the file's content, are written to the run's `context`: `[{name, version, values}]`. Together they must be JSON of
  at most 256 Ki characters, as a step's result, or the server doesn't start.
- **Steps compute with the copy**, in every attempt and after a restart, not with the file as it is now. A run that a
  deploy cut short goes on with the values it started with. A copy that the workflow's schema now refuses, or a run
  without one, fails the run before any step: change the workflow's `version` along with a schema.
- **A change is a pull request and a deploy**, as for the code next to it.

Only reading files is built. Reading from business-context-service would change how `load` reads, and would change no
use case.

**Why it is built this way.** These were the choices, and why each was taken:

| Question | Chosen | Instead of | Why |
|---|---|---|---|
| Who reads the file? | the platform, in `context` | the use case, at import | Checking at startup, the version and the copy on the run are then the same for every use case, and so is the one place to change when the values move |
| Where do the values live for now? | in the use case's folder | a settings table and admin page in this server | A table here would be a second place where business rules are written, beside business-context-service, against writing context once. A file costs nothing to run |
| When do they move, and where to? | into business-context-service, once a team that doesn't use git must change its values | staying in git | That service is where the teams already write their context. The move changes how `load` reads; its version is the service's version id. Read through the gateway's business-context connector if it can return a file exactly, so that the run's identity and the connector's reader lists apply |
| What does a run keep? | the values, with their version | the version only | Retries and resumed runs must compute with what the run started with, and the service serves only its newest build. The record also says exactly what a run used |
| Which file goes where? | the one who must approve a change decides | everything in one place | If an engineer must, because code, tests or a caller's contract change with it, the file stays in the use case's folder. If the business team alone decides, it belongs in business-context-service. The news event types stay in the folder: callers read their ids, and the code treats one specially |

Agents don't use this: they read their notes through a gateway tool, and a turn's trace records its prompt versions.

### Schedules

A workflow can run by itself. It declares a `schedule`: a cron expression, a timezone, and the parameters of the runs
that the schedule starts ([`schedule.py`](../apps/agent-chat/src/agent_chat/run/schedule.py)).

```python
Workflow(
    "lead-generation", "1", steps,
    service_identity=ServiceIdentity("lead-generation", "LEAD_GENERATION_GATEWAY_KEY"),
    schedule=Schedule("0 6 * * 1", "Europe/Vilnius", {"market": "LT"}),  # Mondays at 06:00 in Vilnius
)
```

The scheduler ([`scheduler.py`](../apps/agent-chat/src/agent_chat/run/scheduler.py)) starts and stops with the server.
Every 30 seconds it looks, for each workflow with a schedule, at the **slots** that have come due since it last looked:
the moments at which the expression is due. It starts a run for the newest one.

- **A scheduled run is started by the schedule and runs as the workflow's service identity.** Its record has `trigger`
  `schedule`, `started_by_kind` `schedule` with the workflow's name as `started_by`, `runs_as_kind` `service`, the
  schedule's parameters, and the slot it is for in `scheduled_for`.
- **A schedule needs a service identity.** Nobody starts a scheduled run, so it can't run as its starter. A workflow
  with a schedule and none stops the server when it starts: `Workflow lead-generation has a schedule and no service
  identity`. So does an expression that isn't cron's, a timezone that the server doesn't know, and parameters that a
  run can't store.
- **The expression has cron's five fields**: minute, hour, day of the month, month, day of the week. It is read in the
  schedule's timezone, which is UTC unless the schedule names another, such as `Europe/Vilnius`. So `0 6 * * *` there
  is 06:00 local time in winter and in summer. [Below](#when-the-clocks-change) is what happens on the two nights when
  the clocks change.
- **One run per slot.** The run's idempotency key is the workflow's name and the slot's time in UTC, such as
  `lead-generation@2027-03-01T04:00:00Z`. Starting a run for the same slot again gives the run that is there. (The
  stored key also has the starter in it, as for every workflow with a service identity: see [storage](#storage).)
- **What became of every slot is recorded**, in the table `schedule_slots`, and stored together with the slot's run
  before its first step begins.
  [Below](#what-became-of-each-slot) are the outcomes and who can read them.
- **After downtime, only the newest missed slot runs, and it is marked late,** however old it is. How far the scheduler
  has looked is stored for each workflow (the table `schedules`), so a starting server knows which slots the last one
  never saw. It starts one run, for the newest of them, and records the ones before it as missed. A run is `late` when
  it starts more than a minute after its slot, for whatever reason, or when its slot was first skipped by a schedule
  that was off.
- **A schedule that is new starts with its next slot.** Nothing is made up for from before the server first saw it.
  The same goes for a workflow that lost its schedule and got one again.
- **A slot is skipped while the workflow's last scheduled run is still going.** So a schedule never overlaps itself.
  The slot is recorded as skipped, and is not made up for when that run ends: the next slot is the next chance. Only
  scheduled runs count. One that a person or a program started doesn't hold up the schedule, nor the other way round.
- **An admin can switch one workflow's schedule off, and on again, without a deploy**:
  `POST /api/workflows/<name>/schedule` with `{"on": false}`. Who did it and when is stored for every change (the
  table `schedule_switches`), and it stays off after a restart or a deploy. A run that is under way goes on. The slots that
  pass are recorded as skipped. Once it is switched on, the newest of them gets its run, marked late, unless a newer
  slot has come due by then; the ones before it get none.
- **The parameters are fixed**, written in the schedule. A workflow whose input changes from run to run loads it in its
  first step. One that gets its input from its caller, like `partnerships-news` with its list of companies, has no
  schedule: the caller starts it.
- **An admin can still start it by hand**, like any workflow. That run has `trigger` `manual`, and runs as the service
  identity too.
- **Admins see the scheduled runs**: `GET /api/runs?trigger=schedule`, and with `&status=failed` the ones that need
  someone. Nobody else can read them, as nobody started them. The [inventory](agents.md#workflows) shows every
  schedule and when it is next due.
- **`SCHEDULER=off` switches the scheduler off** for the whole server, for local runs and second instances: no run is
  started by a schedule. Everything else goes on, including starting the workflow by hand and resuming a scheduled run
  that a restart cut short. Nothing is recorded in the meantime. Once it is on again, the slots that passed are
  handled as after downtime: the newest gets its run, marked late, and the ones before it are recorded as missed.

**The server must run as a single instance while the scheduler is on.** What keeps a slot to one run is the run's
record, and each instance has its own database, a local file. A second instance would not see the first one's runs: it
would start its own run for every slot, and whatever the workflow sends would be sent twice. If a second instance is
ever started, for a test or by mistake in a deployment's settings, set `SCHEDULER=off` on it. There is no lock between
instances.

#### What became of each slot

`GET /api/workflows/<name>/schedule`, for admins, has the newest 200 records, with the switch and who changed it:

```
{
  "on": true,
  "switches": [{ "on": true, "changedBy": "root@example.com", "changedAt": 1803877200000 }, ...],
  "slots": [{ "slot": 1803880800000, "firstSlot": 1803880800000, "count": 1, "outcome": "started",
              "runId": "...", "recordedAt": 1803880812000 }, ...]
}
```

| `outcome` | The slot |
|---|---|
| `started` | got the run `runId` |
| `started_late` | got the run `runId`, more than a minute after the slot or after it had been skipped by a schedule that was off |
| `skipped_overlap` | got no run: the workflow's last scheduled run was still going |
| `skipped_off` | got no run: the workflow's schedule was switched off |
| `missed` | got no run: the scheduler didn't look in time, and a newer slot had come due since |

A slot has a row of its own, except in a gap. When the scheduler finds several slots at once, the newest has its own row,
and all of the ones before it share one, from `firstSlot` to `slot`, with their number in `count`. That is on purpose: a
schedule that is due every minute misses 10,000 slots in a week, which would make one look slow and fill the table. They
are counted up to 1,000 (`COUNT_UP_TO` in `scheduler.py`); beyond that `count` is `null`. So a look writes at most two
rows for each workflow, and the table grows by at most one for each slot. Like the runs, the rows are never cleaned up. A
row stays when its run is deleted.

The log has a warning for a run that starts late, for a slot that is skipped because of an overlap, and for the slots of
a gap.

#### When the clocks change

The slots are those of Debian's cron, as the `cronsim` library works them out:

| The night | A fixed time in the hour, such as `30 3 * * *` | A repeating time, such as `*/15 * * * *` |
|---|---|---|
| Forward: an hour doesn't exist | due once, at the first minute after the gap | no slots in the missing hour |
| Back: an hour comes twice | due once, the first time | due in both hours |

A time outside that hour is not affected, apart from being an hour earlier or later in UTC from then on.

**Why it is built this way.** These were the choices, and why each was taken:

| Question | Chosen | Instead of | Why |
|---|---|---|---|
| Where is the clock? | in this server: a small loop in `run` | the calling app or a CI schedule that calls the API; the scheduler of a durable-execution engine | The schedule is reviewed with the workflow's code, is on the run's record and in the inventory, and runs under the one identity model. A clock outside leaves a long-lived API key in another system, and a tick missed while the server is down is the caller's problem. It stays right where the caller owns the input, as for `partnerships-news`. An engine brings a database or a server of its own to run: that is the answer once runs must wait days for an approval, not before |
| What does a scheduled run run as? | the workflow's own service identity, and a schedule can't be declared without one | the admin who set it up; one account for the whole platform | A job that nobody starts must not have one person's rights, nor stop when they leave. One account for everything would need every workflow's rights, and the gateway's log couldn't tell the workflows apart |
| What keeps a slot to one run? | the run's idempotency key, made of the workflow's name and the slot's time | remembering it in memory; a lock | The table of runs already answers a repeated key with the first run, and it outlives a restart. Nothing new had to be built or trusted |
| How does it know what it missed? | a stored time for each workflow: how far it has looked | working it out from the newest run; nothing stored | Without it a new schedule would at once run for a slot from before it existed, and a run that an admin deleted would be started again |
| What about slots missed while the server was down? | the newest one only, however old it is, marked late; the others are recorded as missed | every missed slot; none | Making up for all of them sends the same report several times at once, and loads the gateway with work nobody waits for. Making up for none loses Monday's job to a ten-minute deploy at the wrong moment, and an age limit would lose a weekly job to an outage of a day |
| The last run is still going at the next slot? | skip the slot, and record that | a second run beside it; wait for the last run | Two runs of one workflow would write to the same places as the same identity, and a step can't see that another run is going. Waiting would pile up slots behind a slow run. A skipped slot is on record, so a schedule that is too tight for its workflow shows |
| How is one schedule stopped? | a switch that an admin sets, stored with who and when | taking it out of the code; only the setting for the whole server | A job that misbehaves must be stopped at once, without a deploy, without failing its run that is under way, and without stopping the other workflows |
| Where are the slots that got no run? | in a table, in one row for a gap | the log; a row for each missed slot | A log line is gone when someone asks. A row for each could be tens of thousands after a long outage, written while everyone else waits |
| What reads the expression? | `cronsim`, a small library with no dependencies of its own | writing a parser; `croniter` | The hard part is the two nights a year when the clocks change, and `cronsim` follows a rule that is written down: Debian cron's. `croniter` brings another package with it. A parser of our own would have to get the same nights right |
| Several instances? | not supported: one instance, and a setting that switches the scheduler off | a lock in a shared database | The server is one instance anyway: turns are in memory and SQLite is a local file. A lock would guard something that can't happen yet. It belongs with the move to a shared database |

### After a restart

When the server starts, it goes on with every workflow run that is still `queued` or `running`. Steps that succeeded are
not repeated; their stored results are used. The step that was cut short is marked `interrupted` and **runs again from
its beginning**, which doesn't count as one of its attempts. So a step with an effect in another system must not assume
that it is the first try. `context.call_tool` sends an idempotency key along, the same in every attempt; a tool that
ignores the key needs a check first. What the step did with `context.once` before it was cut short is not done again: it
gets the stored results.

A run fails instead of going on when:

- its workflow is gone, or has another version than the one that started the run
- whoever started it could no longer start it: a person who is no longer allowed to sign in, or who is no longer an
  admin or named by the workflow; a removed API key, or one that the workflow no longer names
- its schedule started it, and its workflow has no schedule any more. `SCHEDULER=off` is not a reason: a scheduled run
  that is under way goes on
- it runs as a service identity that its workflow no longer declares, or whose key is no longer set. A run goes on as
  what its record says it runs as, or not at all
- the same step was cut short 3 times, as it may be what brings the server down
- the run has no copy of a source of settings that the workflow declares, or its copy fails the schema

### Endpoints

| Request | For | Answer |
|---|---|---|
| `GET /api/runs?kind=&status=&trigger=` | signed-in people: the runs they started; admins: everyone's, which includes the runs that a schedule started | the newest 200, without parameters, context and steps. `trigger` is `chat`, `api`, `manual` or `schedule`; anything else gets `422` |
| `GET /api/runs/<id>` | the same, and programs: the runs that their API key started | the run with its parameters, the settings it was given (`context`), and every attempt at its steps, with each step's result; else `404`. With `?trace=true`, each attempt also has `spans`: the model and gateway tool calls it made; a program gets `403` for that |
| `POST /api/workflows/<name>/runs` | admins and the people the workflow names, from the platform's own pages; programs whose API key the workflow names | `202` with `runId` and `status`; `200` for a run that exists already; `400` for parameters that are too large; `404` for a workflow that doesn't exist or that the caller may not start |
| `GET /api/workflows` | admins and `INVENTORY_READERS` | every registered workflow: its version and steps, what it runs as, who may start it, and its schedule with the time it is next due and whether it is switched on. See [the inventory](agents.md#the-inventory) |
| `GET /api/workflows/<name>/schedule` | admins | whether the workflow's schedule is on, who switched it and when, and [what became of its slots](#what-became-of-each-slot); `404` for a workflow without a schedule |
| `POST /api/workflows/<name>/schedule` | admins, from the platform's own pages | `{"on": false}` switches the workflow's schedule off, `{"on": true}` on; answers like the `GET`. Asking for what it is already changes nothing |
| `DELETE /api/runs/<id>` | admins, from the platform's own pages | `200` once the workflow run and its steps are deleted; `409` while it is queued or running; `404` for a chat turn's run, which is deleted with its conversation |

```
POST /api/workflows/<name>/runs
Authorization: Bearer <key from API_KEYS>
{ "parameters": { ... }, "idempotencyKey": "optional, at most 200 characters" }
```

A program reads a run that it started with `GET /api/runs/<id>` and the same API key: how far it is, and when it has
succeeded, the result, which is the `output` of its last step. It can't list runs, and gets `404` for a run that
anyone else started. A worked example is in
[the first use case's README](../use_cases/partnerships_news/README.md#reading-the-results-from-another-app).

## Prompt versions

Admins edit the agents' prompts at `/admin/prompts`. Every save, reset or restore adds a new version, and the newest one
is in effect. A turn reads the prompts once, when it starts, and its trace records which versions it used.

The agents' defaults are in their files in [`agents/`](../agents), and the orchestrator's is in `run/definitions.py`.
Changing a default reaches only prompts that have no saved version.

## Storage

One SQLite file, `agent-chat.sqlite` in `DATA_DIR`. The tables are created at startup if they are missing; there is no
migration tool.

**Columns added later.** A table that an earlier version made is not created again, so a new column is added to it at
startup. So far these are columns of `runs`: `context`, which is `[]` for the rows from before it, and
`started_by_kind`, `started_by` and `started_by_subject`
([`db.py`](../apps/agent-chat/src/agent_chat/core/db.py), `_add_started_by`). Each of those three is added with
`ALTER TABLE runs ADD COLUMN` if it is missing, and then filled from `runs_as*` for the rows that have none: until
then a run ran as whoever started it. No other column of a row changes, and no row is lost. Every statement can be
repeated, so a start that was cut short is finished by the next one. `scheduled_for` and `late` are added the same
way, and stay empty in the rows from before them: no schedule started those runs.

The three columns may be empty in the schema, though every row has them once the server has started. So the version
before can still write to the table after a rollback, and its rows are filled in at the next start. That version
doesn't know runs that run as a service identity: it fails an unfinished one instead of resuming it. A version from
before schedules does the same with an unfinished run that a schedule started, and starts no scheduled runs.

The table still keeps idempotency keys apart by `runs_as*`, from when that was the starter, as SQLite can't change a
table's constraint without the table being rebuilt. Every starter of a workflow with a service identity has the same
`runs_as`, so for those runs `idempotency_key` has the starter in it: `["api_key", "evals", "monday"]`. A repeated
request is looked up by who started the run, under both forms of the key. So it also finds a run from before the
workflow gained or lost its service identity.

```mermaid
erDiagram
  conversations ||--o{ turns : "has"
  turns ||--o{ spans : "has"
  spans |o--o{ spans : "parent_id"
  turns |o--o| runs : "a chat turn's"
  runs ||--o{ steps : "has"
  runs ||--o{ step_items : "has"
  steps ||--o{ step_spans : "has"
  conversations {
    text id PK
    text owner "email, or api:name"
    text title
    text messages "JSON"
    integer created_at
    integer updated_at
  }
  turns {
    text id PK
    text conversation_id FK
    text owner "who asked"
    text source "ui or api"
    text question
    text answer
    text status "running, ok, error"
    text error
    integer started_at
    integer ended_at
  }
  spans {
    text id PK "also the request id"
    text turn_id FK
    text parent_id
    text kind "agent, model, tool, external"
    text name
    text status
    text input "JSON"
    text output "JSON"
    text attrs "JSON"
    text error
    integer started_at
    integer ended_at
  }
  runs {
    text id PK "for a chat turn, the turn's id"
    text kind "chat, workflow"
    text name
    text version
    text trigger "chat, api, manual, schedule"
    text runs_as_kind "person, api_key, service"
    text runs_as "email or name"
    text runs_as_subject "a person's id at the provider"
    text started_by_kind "person, api_key, schedule"
    text started_by "email or name"
    text started_by_subject "a person's id at the provider"
    text parameters "JSON"
    text context "JSON: the settings it was given"
    text idempotency_key "the starter's"
    bigint scheduled_for "the slot of a scheduled run"
    integer late "1: a scheduled run that started late"
    text turn_id FK
    text status "queued, running, succeeded, failed, cancelled"
    text error
    bigint input_tokens
    bigint output_tokens
    bigint created_at
    bigint started_at
    bigint ended_at
  }
  steps {
    text id PK
    text run_id FK
    text name
    integer position "1 is the first"
    integer attempt "1 is the first"
    text idempotency_key "run and step"
    text status "running, succeeded, failed, interrupted"
    text input "JSON"
    text output "JSON"
    text error
    bigint started_at
    bigint ended_at
  }
  step_items {
    text idempotency_key PK "run, step and item"
    text run_id FK
    text output "JSON"
    bigint created_at
  }
  step_spans {
    text id PK "for a tool call, also the request id"
    text step_id FK "the attempt"
    integer position "1 is the attempt's first call"
    text kind "model, tool"
    text name "the model, or the tool"
    text status "running, ok, error"
    text input "JSON"
    text output "JSON"
    text attrs "JSON"
    text error
    bigint started_at
    bigint ended_at
  }
  schedules {
    text workflow PK "its name"
    bigint checked_until "how far the scheduler has looked"
  }
  schedule_slots {
    text workflow PK "its name"
    bigint slot PK "the last one of the row"
    bigint first_slot "the same, unless a gap's slots share the row"
    bigint count "empty: too many to be counted"
    text outcome "started, started_late, skipped_overlap, skipped_off, missed"
    text run_id "of the run that the slot got"
    bigint recorded_at
  }
  schedule_switches {
    text workflow PK "its name"
    integer position PK "1 for the first change"
    integer is_on "1: switched on, 0: switched off"
    text changed_by "the admin's email"
    bigint changed_at
  }
  prompt_versions {
    integer id PK
    text key "agent and field"
    text text
    text note
    text created_by
    integer created_at
  }
```

Times are milliseconds since 1970 (UTC). Deleting a conversation deletes its turns, their spans and their runs. Deleting
a workflow run deletes its steps, their items and their spans. `parent_id` is not a declared foreign key.
`prompt_versions` has no link in the schema either: a trace names the versions in its attributes. Nor has
`schedules`, which has one row for each workflow that has a schedule, and `schedule_slots` and `schedule_switches`, whose
rows stay when a run is deleted or a workflow loses its schedule.

## Limits of the current deployment

- **One pod only.** Running turns are kept in memory and SQLite is a local file. A second pod wouldn't know the first
  one's turns or conversations. Scaling out needs a shared store for both.
  The old process must also stop before a new one starts: a starting server resumes every unfinished workflow run, even
  one that another process is still working on.
  The scheduler adds a reason: two instances would each start a run for every slot of a
  [schedule](#schedules). Any instance beyond the first needs `SCHEDULER=off`.
- **A restart ends running turns.** They are marked as failed, with "the server restarted during this turn". Workflow
  runs [go on](#after-a-restart).
- **`DATA_DIR` must be persistent.** In the vibe environment only `/data` is.
- **Nothing is cleaned up.** Conversations and traces stay until someone deletes the conversation, and workflow runs,
  with the spans of their steps, until an admin deletes them. The records of schedules' slots and switches always stay.
- **One image per repo.** The vibe environment deploys one, so the server's image also holds the pages.
