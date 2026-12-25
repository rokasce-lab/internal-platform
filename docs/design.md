# Design decisions

What the platform is, how its layers divide the work, and why it is built the way it is. This page is for the engineers
and the manager who own the platform, and for reviewers who were not part of the discussions. How things work today is in
[architecture](architecture.md) and [identity](identity.md); this page records the decisions behind them.

**How statements are sourced.**

| Mark | Meaning |
|---|---|
| (no mark) | Checked in this repo: its code, its docs, or its history (`git log` and the merged pull requests) |
| **Handoff, not verified** | Taken from the handoff document about systems whose code is not in this repo: the MCP gateway, its backends (the connectors) and business-context-service. Nobody checked these statements here |
| **Reason not recorded** | The decision is visible in the repo, but no doc, comment, commit or pull request says why it was made |

The four layer decisions were made on 24 December 2026, by accepting the recommendations of a proposal on the five
layers. They were built the same day, in pull requests #14 to #17: each decision below says what was built and which
details the build settled. What they commit the team to and is still not done is in
[Built, and what is left](#built-and-what-is-left).

**Words used.** The *MCP gateway* is the company's gateway to tools and data, and the *model gateway* is nexos.ai. A
*use case* is a folder in [`use_cases/`](../use_cases/README.md). A *run* is one chat turn or one workflow run.

## Contents

- [What the platform is](#what-the-platform-is)
- [The layers](#the-layers)
- Layer decisions:
  [1. Use-case code reaches systems only through the gateways](#1-use-case-code-reaches-systems-only-through-the-gateways),
  [2. Unattended work runs as one service identity per workflow](#2-unattended-work-runs-as-one-service-identity-per-workflow),
  [3. A workflow's settings live in its use case's folder, for now](#3-a-workflows-settings-live-in-its-use-cases-folder-for-now),
  [4. The schedule clock lives in this server](#4-the-schedule-clock-lives-in-this-server)
- Earlier decisions:
  [5. One repo, grown from the proof of concept](#5-one-repo-grown-from-the-proof-of-concept),
  [6. Layers as subpackages, with `use_cases/` beside them](#6-layers-as-subpackages-with-use_cases-beside-them),
  [7. Agents are reviewed definition files](#7-agents-are-reviewed-definition-files),
  [8. A hand-written workflow runner, with no engine yet](#8-a-hand-written-workflow-runner-with-no-engine-yet),
  [9. The token naming the person is off by default](#9-the-token-naming-the-person-is-off-by-default),
  [10. An allowlist in the app decides who may sign in](#10-an-allowlist-in-the-app-decides-who-may-sign-in),
  [11. Only a conversation's owner may ask in it](#11-only-a-conversations-owner-may-ask-in-it),
  [12. Each API key has its own gateway credential](#12-each-api-key-has-its-own-gateway-credential),
  [13. In the news use case, one item's failure is not the run's](#13-in-the-news-use-case-one-items-failure-is-not-the-runs)
- [Built, and what is left](#built-and-what-is-left)
- [Open questions](#open-questions)

## What the platform is

One server, [`apps/agent-chat`](../apps/agent-chat), that does AI work for the company's people and programs: a web chat
answered by data agents, a tool API for programs, and workflows of fixed steps that projects add in their own folders in
`use_cases/`. It signs people in, decides as whom each run acts, records every run, and reaches models and data through
two gateways. Its parts are described in [architecture](architecture.md).

**The rules it keeps.**

1. **One way out.** The work of a run reaches a model only through the model gateway, and every other system only through
   the MCP gateway. The platform itself also reaches the sign-in provider and business-context-service, each from the
   layer that owns it ([decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways)).
2. **Every run acts as someone the gateway can tell apart:** a person, a program by its API key, or a workflow by its
   own service identity. It never borrows another's credential
   ([decisions 2](#2-unattended-work-runs-as-one-service-identity-per-workflow),
   [12](#12-each-api-key-has-its-own-gateway-credential)).
3. **The gateway decides on data access.** The platform picks the credential; what that credential may reach is the
   gateway's policy. A tool prefix keeps an agent on topic and is not access control.
4. **What runs is reviewed.** Agents are files and use cases are code, both changed by pull request
   ([decisions 6](#6-layers-as-subpackages-with-use_cases-beside-them), [7](#7-agents-are-reviewed-definition-files)).
5. **Every run is recorded** with who it ran as, what started it, how it ended and what it used.
6. **A use case changes nothing in the platform.** It imports only what the platform's packages name in `__all__`, and
   anything more is a platform change reviewed on its own.

## The layers

The server's package has one folder per layer, over a shared `core`; [architecture](architecture.md#layers) has what
each may import and where every module is. This table is what each layer is responsible for, as decided, and what is in
it today.

| Layer | Owns | Must not own | Today |
|---|---|---|---|
| `entrypoints` | Turning an outside request into "start or continue this run, started by X", after checking the sender. Answering in the trigger's own form | Rights, the work itself, retries | Web chat, tool API, starting a workflow by hand or by API, and the admin endpoints that switch a schedule off and on and show what became of its slots. The clock is not here: see `run` |
| `identity` | Who started a run, what it runs as, who may start what, and which credential the MCP gateway is shown | What an identity may reach inside a system (the gateway's policy); any system's own credential | Sign-in, sessions, allowlists, API keys, the token naming the person (off), "started by" and "runs as", and a workflow's service identity with its own gateway key ([2](#2-unattended-work-runs-as-one-service-identity-per-workflow)) |
| `run` | Doing the work: the agent loop, the orchestrator, chat turns, the workflow runner and its records, the scheduler, loading use cases, the agents' files and prompts | Credentials; how a system is reached | As described. The scheduler is a loop in this layer that starts a workflow's runs when its schedule is due ([4](#4-the-schedule-clock-lives-in-this-server)) |
| `context` | Handing a run the business values it needs, exact and versioned, and recording which version it used. The pass-through to business-context-service's page | The content, its editing and its review (business-context-service); data queries | The pass-through, and the reader of a workflow's settings files, whose checked values and version go on every run ([3](#3-a-workflows-settings-live-in-its-use-cases-folder-for-now)) |
| `gateways` | Every connection that a run's work makes out of the platform, to models and to tools, with the credential that `identity` picked and the id that joins a call to the run | A system's credential, access policy, what a use case makes of an answer | A model client with `complete` for steps; a tool client for agents, and one call of a gateway tool for a step, behind `StepContext.call_tool` ([1](#1-use-case-code-reaches-systems-only-through-the-gateways)) |
| `core` | Settings, the database, traces, the message format | Any layer's logic | As described |

There is no `connectors` layer. A connector is a backend behind the MCP gateway that holds one system's credential,
built and run with the gateway, not in this repo. The empty package of that name was removed
([decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways)).

**A chat request and a scheduled workflow, passing through the layers.** A scheduled run comes in through no
entry point: the scheduler in `run` finds that a slot of the workflow's schedule is due.

```mermaid
flowchart TB
  person(["A person asks in the web chat"])
  clock(["The clock reaches 06:00 on a Monday"])

  subgraph EP["entrypoints"]
    ep1["POST /api/chat with a session cookie"]
  end
  subgraph SCH["run: the scheduler"]
    sch["every 30 s: is a slot of the<br/>workflow's schedule due?"]
  end
  subgraph ID["identity"]
    id1["started by ana, runs as ana"]
    id2["started by the schedule, runs as<br/>the workflow's own service identity"]
  end
  subgraph RUN["run"]
    run1["chat turn: the orchestrator, then an agent<br/>run record, trigger chat"]
    run2["workflow run: steps in order, with retries<br/>run record, trigger schedule, one per slot"]
  end
  subgraph CTX["context"]
    ctx1["the agent reads its notes through a gateway tool;<br/>prompt versions go on the trace"]
    ctx2["the steps get the run's copy of the checked<br/>settings; their version is on the run"]
  end
  subgraph GW["gateways: the only way out"]
    gw1["model calls; tool calls with the agent's key,<br/>or a 5-minute token that names ana"]
    gw2["complete() for a model; call_tool()<br/>with the service identity's key"]
  end

  person --> ep1 --> id1 --> run1 --> ctx1 --> gw1
  clock --> sch --> id2 --> run2 --> ctx2 --> gw2

  mg1[("model gateway")]
  tg1[("MCP gateway: ana's rights")]
  mg2[("model gateway")]
  tg2[("MCP gateway: the service's rights")]
  c1["connector: BigQuery"]
  c2["connectors: Slack, Ahrefs"]
  gw1 --> mg1
  gw1 --> tg1 --> c1
  gw2 --> mg2
  gw2 --> tg2 --> c2
```

The connectors named are examples, behind the MCP gateway and outside this repo. What sits behind the MCP gateway is
**Handoff, not verified**.

---

## Layer decisions

Each decision below has the same parts: the question, the decision, why, the options considered and why each lost, what
it commits the team to, what was built and the details the build settled, with their reasons, and what would change
it.

### 1. Use-case code reaches systems only through the gateways

**Question.** May use-case code open a connection to a system directly, with a credential held in this server, or only
through the MCP gateway?

**Decision.** Only through the gateways. A use case reaches a model with `complete` and every other system with
`call_tool`, as the run's identity. Every system a workflow needs is a connector behind the MCP gateway.
"Connector" means such a backend, so the empty `connectors` package in this repo is removed. The platform itself still
reaches four things directly, each from the layer that owns it: the sign-in provider, the two gateways, and
business-context-service.

**Why.**

- **A credential in this process is readable by every use case.** A use case is code in the server and runs with all of
  its rights ([use cases](../use_cases/README.md#good-to-know), [security review](security-review.md#what-the-design-trusts)).
  Behind the gateway, a system's credential never enters the process: the connector holds it (**Handoff, not verified**).
- **The gateway grants tools per identity and logs every call** (**Handoff, not verified**). A direct client has neither,
  so it would undo [decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow) for that system.
- **A workflow without a model fits unchanged.** MCP is a way to call a named tool with arguments, which is all the
  client in [`gateways/mcp.py`](../apps/agent-chat/src/agent_chat/gateways/mcp.py) does.
- **Fewer ways for web text to reach inside.** The server's pod can reach other internal services, as the cluster has no
  network policies (**Handoff, not verified**). A fetch from this process could be steered at them by text from the web;
  an isolated connector is a safer place for it. (This point is an assumption.)
- It is the same rule the agents already follow: they reach data only through the MCP gateway.

**Options considered.**

| Option | Why it lost |
|---|---|
| Direct clients in `connectors/`, each with its own credential, as the package's README described | Fast for the first API with a key, but puts that key where every use case can read it, outside the gateway's grants and log. It breaks the rule the day it is used |
| Keep `connectors/` as typed wrappers over gateway tools | Nothing to put in it yet. A wrapper over a gateway tool is a gateway client and belongs in `gateways` |
| Each use case opens its own MCP client | Credential handling copied into every use case, and no shared trace. `call_tool` in `gateways` does it once |
| A step runs a small agent to call the tool | A model in a job that needs none: cost, and answers that vary |
| **Remove the package; every system is a connector behind the gateway** | Chosen. The layout says what the rule says. The connector layer still exists in the platform, behind the gateway |

**What it commits the team to.**

- Every new system needs a connector from the gateway's owners, and the team depends on their pace.
- The MCP gateway must be fit for unattended daily jobs. It is a sandbox with one replica today, allowing 600 requests a
  minute per key and waiting 90 seconds for a backend (**Handoff, not verified**).
- Building `call_tool` for steps, with the run's identity, the step attempt's id as the request id, and a trace. Built:
  see below.
- Telling the gateway's owners which connectors the first use cases need, and what workflows need from each: structured
  results with an output schema, tools that take a batch, writes that are safe to repeat.
- The news use case's source stays where it is. `ModelSearch`
  ([`sources/model_search.py`](../use_cases/partnerships_news/sources/model_search.py)) is a prompt and a parser around
  `complete`; it holds no key and no address, so it is not a connector. A use case's `sources/` holds the shape of a
  question and its answer, never a credential.

**What was built** (pull request #15).

- **The package is gone.** `agent_chat.connectors` was removed with its row in
  [`test_layers.py`](../apps/agent-chat/tests/test_layers.py), and the docs now use "connector" only for a backend
  behind the MCP gateway ([architecture](architecture.md#one-way-out)). There are no recorded exceptions.
- **A step calls a tool with `await context.call_tool(name, arguments)`.** The call itself is `call_tool` in
  [`gateways/mcp.py`](../apps/agent-chat/src/agent_chat/gateways/mcp.py); a use case reaches it through `StepContext`
  in `run`, which holds what the run runs as and the step's idempotency key. `agent_chat.gateways` names only
  `complete`, `Completion` and `ToolError` for use cases. It returns the tool's structured result, else its text.
- **As the run's identity, and no other.** The gateway is shown the key of what the run runs as: the workflow's service
  identity, or the program whose API key started it. A run that runs as a person has no credential for a step, as the
  token naming the person is made for an agent's run, so its first tool call ends the step and says the workflow needs a
  service identity ([identity](identity.md#in-a-workflows-step)).
- **Each call is traced.** Every model and tool call that a step makes is a span of that attempt, in the table
  `step_spans`, with what was sent and what came back. Each request carries the span's id, which joins it to the
  gateway's usage log.

**Settled while building.**

| Detail | Settled as | Why |
|---|---|---|
| Who may read a step's trace? | admins and the person who started the run, with `GET /api/runs/<id>?trace=true`. A program, which can read the runs its key started, gets `403` for the trace | The spans hold the use case's prompts and the tools' raw results. Before this, a program read only the parameters and what each step chose to return; a review of the pull request asked whether programs should now see the rest, and the answer was no ([`run_api.py`](../apps/agent-chat/src/agent_chat/entrypoints/run_api.py)) |
| A tool the run's identity is not granted? | the step ends at once (`GiveUp`), with a message that says the identity is not granted the tool: when the gateway doesn't list the tool for that identity, before it is called, and when the gateway answers `403` | Another attempt would be refused too. A tool that answers with an error is different: it raises `ToolError`, which the step may catch, and an unreachable gateway or a `5xx` fails the attempt, which is tried again |
| How does a connector avoid repeating a write? | every call carries an `idempotencyKey` in the MCP request's `_meta`: the step's key, or inside `context.once` the item's, the same in every attempt and after a restart. A connector that writes keeps each key, per tool, in one of three states: no call with it has written (a call is a fresh try); a call with it is under way (a second call waits for that outcome, or fails so that it can be tried later, and starts no second write); a call with it has written (no second write, and the first call's result is the answer). A call that failed without writing returns the key to the first state | A step that a retry or a restart runs again must not write twice. The second state is there because a step's time limit, 60 seconds by default, can be shorter than the gateway's wait for a backend: the next attempt can arrive while the first write is still going. The contract is the connector's to keep: see [architecture](architecture.md#the-workflow-runner), "Written once" |
| One connection per call? | yes: each call opens its own gateway session, so it is six requests against the gateway's limit per key | A step may call tools from several tasks at once, and the MCP client must be left by the task that entered it |

**What would change it.** Any of these makes a direct client a recorded exception, with an owner, an end date, and a line
in the inventory: the gateway's owners can't deliver a connector within about two weeks of a use case needing it;
payloads that MCP carries badly, such as large files; volumes above the gateway's limit; a gateway that is still a
sandbox when a daily job depends on it.

### 2. Unattended work runs as one service identity per workflow

**Question.** What does a run that nobody started by hand, such as a scheduled one, run as?

**Decision.** One service identity per workflow, with its own gateway key, granted only that workflow's tools at the
gateway. The run records both who started it and what it runs as.

**Why.**

- **Least privilege, per workflow.** The gateway can grant each workflow exactly its tools, and its log names the
  workflow.
- **It matches what exists.** An API key with its own gateway key (`API_GATEWAY_KEYS`,
  [decision 12](#12-each-api-key-has-its-own-gateway-credential)) is already a service identity, for a program outside
  the platform. The gateway already has shared identities for jobs (**Handoff, not verified**).
- A team's job must not stop when one person leaves, nor run with one person's rights.

**Options considered.**

| Option | Why it lost |
|---|---|
| The admin who set it up | Nothing to build, but a team's job runs with one person's rights, and stops when they leave |
| One service account for the whole platform | One identity to manage, but it needs every workflow's rights, and the gateway's log can't tell workflows apart |
| **One service identity per workflow** | Chosen. Costs one more identity per workflow for the gateway's owners to issue |

**What it commits the team to.**

- A third kind of identity, `service`, beside `person` and `api_key`, which resuming a run after a restart checks too.
  Built: see below.
- "Started by" and "runs as" as two fields, where a workflow used to run as whoever started it. Built.
- The gateway's owners issue one identity and one group per workflow, and Security reviews the list
  ([the list of workflows](security-review.md#the-lists-of-agents-and-workflows)). Not done: what the gateway grants
  each service identity has not been checked ([gap 17](security-review.md#known-gaps)).
- **A limit that stays.** A key per workflow limits what each workflow can do at the gateway and makes its calls
  traceable. It does not protect one use case's key from another use case's code, since all run in one process. Review
  does that.

**What was built** (pull request #16; the schedule's part in #17).

- **`ServiceIdentity(name, key_env)`**
  ([`identity/credentials.py`](../apps/agent-chat/src/agent_chat/identity/credentials.py)), declared on a workflow: a
  name, and the environment variable with its own gateway key, never the key. Every run of that workflow runs as it,
  whoever started the run. A workflow without one runs as its starter. No use case in `use_cases/`
  declares one yet; only the tests' workflows do, such as the `morning_report` fixture.
- **The server doesn't start** when a declared identity's variable is not set, when another workflow declares the same
  name or variable, or when the variable is an agent's key. No key is ever taken in place of another.
- **Each run records both** `started_by*` (a person, an API key, or a schedule) and `runs_as*` (a person, an API key, or
  `service`). Who may read a run goes by who started it ([identity](identity.md#runs)).
- **Who may start which workflow:** an admin any; a person who is no admin one that names their email in
  `allowed_people`; a program one that names its key in `allowed_api_keys`.
- **A workflow with a schedule must have a service identity**, or the server doesn't start: nobody starts a scheduled
  run, so it can't run as its starter.
- **After a restart** a run goes on as what its record says it runs as, or fails: when its workflow no longer declares
  that service identity, or its key is no longer set, or its starter could no longer start it.
- **`GET /api/workflows`** lists every workflow for admins and `INVENTORY_READERS`: what it runs as, the variable with
  its key, and who may start it ([agents](agents.md#workflows)).

**Settled while building.**

| Detail | Settled as | Why |
|---|---|---|
| Does a workflow's service identity depend on who starts the run? | no: with one, every run runs as it, also one that an admin or a program starts by hand | **Reason not recorded.** What is recorded is the consequence: whoever may start such a workflow gets work done, and reads its results, with the service identity's rights ([gap 16](security-review.md#known-gaps)), so a workflow names in its lists only those who may see what it returns |
| Does a repeated start still find the first run when the workflow gains or loses a service identity in between? | yes: idempotency keys go by who started the run. Where all starters share one `runs_as`, the stored key has the starter in it, and a repeated request is looked up under both forms ([storage](architecture.md#storage)) | "The same caller's retry gets the run it started, whatever the deploy in between changed" ([`test_workflow_identity.py`](../apps/agent-chat/tests/test_workflow_identity.py)). The table's unique key is still on `runs_as*`, as SQLite can't change a table's constraint without rebuilding the table |
| Who sees people's addresses in the list of workflows? | admins only. `INVENTORY_READERS` get how many people a workflow names, not their emails, and not who switched a schedule | Inventory readers, such as Security, get no other admin right. A review of the pull request found that the list gave them people's emails, and they were hidden |

**What would change it.** The gateway's owners won't issue an identity per workflow: then one platform identity, with
each workflow's tools listed and enforced here, which is weaker. Separately, if the platform opens to many more people
before the token naming the person is live, add a list of allowed people to an agent's file.

### 3. A workflow's settings live in its use case's folder, for now

**Question.** Where do the exact values a workflow depends on live: the score at which an event is kept, how many days
back to look, the list of event types?

**Decision.** In the use case's folder, read through the platform: a small reader in `context` checks the files against
a schema when the server starts, hands a step the values, and the run records the version and a copy of them. When a team
that does not use git must edit its values, they move into business-context-service, read through the same reader. A
settings table in this server is used only if the service's owners decline.

**Why.**

- **Exact and versioned.** When this was decided, the news use case's values were constants in code or a file that the
  use case read at import, and a run recorded nothing about them. With the reader, a run says which values it used, and
  a retry or resumed run computes with the copy.
- **Context is written once.** A settings store here would make this repo a second place where business rules are
  written, beside business-context-service.
- **One reader, two places.** A use case doesn't change when its settings move from its folder to the service.
- **Who approves a change decides where a file lives.** If an engineer must, because code, tests or a caller's contract
  change with it, it lives in the folder. The news event types stay there: their ids are part of the result callers read,
  and the code treats one id specially.
- Today business-context-service has no schemas, a model decides which file a line lands in, and readers get only the
  newest build (**Handoff, not verified**), so it can't yet serve exact, versioned values.

**Options considered.**

| Option | A value changes by | Why it lost, or won |
|---|---|---|
| Pass-through only, as today | Pull request and deploy | Leaves values as constants, unchecked, and unrecorded on the run |
| **A reader here, over files in the use case's folder** | Pull request and deploy | Chosen for now. No other team needed, no second store |
| A settings table and admin page here, like prompt versions | An admin, at once | A second store of business rules beside the service. Only if the service's owners decline the next option |
| A settings kind in business-context-service, read exactly and by version | The owning team, on the service's page | The target once a team must edit its own values. Needs work from the service's owners |

**What it commits the team to.**

- For now, a changed value is a pull request and a deploy.
- A `context` field on the run, with one entry per source: its name, its version (the file's content hash now, the
  service's version id later) and, for a workflow, the values copied when the run starts. Built.
- Later, work in business-context-service by its owners: exact reads and a version in the answer. When that comes, read
  through the gateway's business-context connector if it can return a file exactly, so the run's identity and the
  connector's reader lists apply (**Handoff, not verified**).

**What was built** (pull request #14).

- **`Settings(name, file, schema)`**, declared on a workflow
  ([`context/workflow_settings.py`](../apps/agent-chat/src/agent_chat/context/workflow_settings.py)). A use case imports
  it from `agent_chat.run` with the rest. The file is YAML or JSON in the use case's folder; the schema is anything
  pydantic checks.
- **Checked when the server starts.** `register` reads and checks every file. A missing file, one that isn't YAML, or a
  value the schema refuses stops the server, with the workflow, the file and the field.
- **A copy on every run.** The run's `context` holds `[{name, version, values}]`, where the version is the SHA-256 of
  the file's content. `GET /api/runs/<id>` returns it. A step reads the copy as `context.settings[name]`, never the
  file as it is now.
- **The news use case uses it.** Its keep score, articles per company and days back moved out of the code into
  [`tuning.yaml`](../use_cases/partnerships_news/tuning.yaml), and its event types
  ([`event_types.yaml`](../use_cases/partnerships_news/event_types.yaml)) are checked by a schema instead of being read by
  the use case at import.
- Only reading files is built. Reading from business-context-service is not.

**Settled while building.**

| Detail | Settled as | Why |
|---|---|---|
| Is the copy checked again? | yes, for every attempt, also after a restart. A run without a copy of a declared source, or whose copy the schema now refuses, fails before any step | The copy is decoded afresh for each attempt, so that what a step changes in it reaches neither the next attempt nor the next step, just as after a restart ([`run/workflows.py`](../apps/agent-chat/src/agent_chat/run/workflows.py)). Checking it before any step makes a copy that the code no longer accepts fail the run at once; a schema change goes with a new workflow `version` ([architecture](architecture.md#a-workflows-settings)) |
| How is the copy checked? | as JSON, the way the run stores it, and at startup too, so that what is checked is what runs get | A review found that a strict schema with a date passed at startup, where YAML gives a date, and then refused every run's copy, where JSON gives text. Checking the copy as JSON fixed it |
| How large may the settings be? | at most 256 Ki characters of JSON together, the same limit as a step's result and a run's parameters, or the server doesn't start | **Reason not recorded** |
| A seam for the second reader? | none: `load` reads files. Reading from business-context-service would change how `load` reads, and no use case | A review of the pull request found that a reader interface with one implementation served no current need, as the move is later work. It was removed |

**What would change it.** A use case whose owners change rules more often than the platform deploys, such as a team that
edits its rules in its own app: then the service comes first.

### 4. The schedule clock lives in this server

**Question.** Which entry point comes next, and where does the clock that starts scheduled runs live?

**Decision.** A schedule is the next entry point, then signed webhooks, then Slack. The clock lives in this server: a
schedule declared on the workflow, run by a small ticker in the `run` layer, for workflows whose inputs the platform can
load itself. A caller that owns the inputs, as the master list app owns its companies for the news use case, keeps
calling the API on its own clock.

**Why.**

- **Most demand.** Four of the five mapped solutions, and lead generation, need a schedule (**Handoff, not verified**).
- **It needs no new outside party**, and it forces the service-identity question that all unattended work shares.
- **Inside, the schedule is reviewed with the code,** is on the run record and in the inventory, and runs under the same
  identity model as everything else.
- One run per tick is already possible: with the tick's time as the idempotency key, the unique key on runs makes a
  second start return the first run.

**Options considered.**

| Option | Why it lost, or won |
|---|---|
| Outside: the calling app or a CI schedule calls the existing API with an API key | Works today with no code, and stays right when the caller owns the inputs. But the platform and its inventory can't see the schedule, a long-lived key sits in another system, and a tick missed while the server is down is the caller's problem |
| **Inside: a schedule on the workflow, a ticker in `run`** | Chosen. More hand-written runner, and safe only with one pod |
| The scheduler of a durable-execution engine | Schedules, timers and waits for approval arrive together, but it is a new database or server to run. Becomes the answer when approval pauses are needed |

Slack went last because it depends on the most: a Slack app, a connector to post replies, a ruling on whether a Slack
user id proves a person, and the token naming the person being live. Webhooks are mostly there: a sender that can send a bearer
key can already start a workflow with an idempotency key.

**What it commits the team to.**

- The server stays at one pod ([limits](architecture.md#limits-of-the-current-deployment)): the ticker is safe only
  while one process runs.
- The hand-written runner grows once more ([decision 8](#8-a-hand-written-workflow-runner-with-no-engine-yet)).
- What a schedule needs from `run`: a `schedule` trigger; the service identity; one run per tick; a rule for missed and
  overlapping ticks (proposed: run the newest missed tick once, skip on overlap, and record both); a source for the
  parameters (fixed in the schedule, or loaded by the first step); a view of failed runs for admins until Slack can tell
  someone; switching a schedule off without a deploy, and listing schedules with their identities beside the agents;
  and in time a retention job, as nothing is cleaned up. All of it is built except the retention job and telling
  someone: see below.
- The schedule waits on the service identity. It did: the schedule was built after it.

**What was built** (pull request #17).

- **`Schedule(cron, timezone, parameters)`**, declared on a workflow
  ([`run/schedule.py`](../apps/agent-chat/src/agent_chat/run/schedule.py)): cron's five fields, read in a timezone from
  the tz database (UTC unless named), and the fixed parameters of every run it starts.
- **The scheduler** ([`run/scheduler.py`](../apps/agent-chat/src/agent_chat/run/scheduler.py)) is a loop that starts
  and stops with the server. Every 30 seconds it looks, for each workflow with a schedule, at the *slots* (the moments
  at which the expression is due) since it last looked, and starts a run for the newest. That run has `trigger`
  `schedule`, is started by the schedule and runs as the workflow's service identity, and records the slot it is for
  (`scheduled_for`) and whether it started `late`.
- **One run per slot.** The run's idempotency key is the workflow's name and the slot's time in UTC, so a second start
  for the slot gets the run that is there, as the decision expected.
- **Admins** see scheduled runs with `GET /api/runs?trigger=schedule`, and those that need someone with
  `&status=failed`. Each schedule, its parameters and when it is next due are in `GET /api/workflows`, the list of
  workflows that [decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow) added, rather than beside the
  agents in `GET /api/agents`.
- **`SCHEDULER=off`** switches the scheduler off for the whole server, for local runs and for any instance beyond the
  first. A scheduled run that is under way is still resumed after a restart.
- No use case in `use_cases/` has a schedule yet; the tests' `morning_report` fixture has one. `partnerships-news` gets its companies from its caller, so the caller
  starts it, as decided.

**Settled while building.** The reasons are in [architecture](architecture.md#schedules), "Why it is built this way".

| Detail | Settled as | Why |
|---|---|---|
| The last scheduled run is still going when the next slot comes? | the slot is skipped and recorded as `skipped_overlap`, and not made up for later. Only scheduled runs count: one started by hand doesn't hold up the schedule | Two runs of one workflow would write to the same places as the same identity, and a step can't see that another run is going. Waiting would pile slots up behind a slow run. A skipped slot is on record, so a schedule too tight for its workflow shows |
| Slots missed while the server was down? | the newest one runs once, marked late, however old it is; the ones before it are recorded as `missed`. How far the scheduler has looked is stored for each workflow, so a new process knows what the last one never saw | Making up for all of them would send the same report several times at once and load the gateway with work nobody waits for. Making up for none would lose Monday's job to a ten-minute deploy at the wrong moment, and an age limit would lose a weekly job to an outage of a day |
| What counts as late? | a run that starts more than a minute after its slot, or for a slot that a switched-off schedule skipped | A scheduler that is up never takes that long: it looks every 30 seconds |
| A schedule seen for the first time? | it starts with its next slot; nothing from before is made up for | Otherwise a new schedule would at once run for a slot from before it existed |
| Which slots are recorded? | every one, in `schedule_slots`: `started`, `started_late`, `skipped_overlap`, `skipped_off` or `missed`. The slots of one gap share one row, with their count | A log line is gone when someone asks. A row for each missed slot could be tens of thousands after a long outage, written while everything else waits |
| Stopping one schedule? | an admin switches it off and on with `POST /api/workflows/<name>/schedule`, without a deploy. Each change is stored with who and when, and holds after a restart. A run under way goes on. Once on again, the newest skipped slot gets its run, late, unless a newer one is due | A job that misbehaves must be stopped at once, without a deploy, without failing its run that is under way, and without stopping the other workflows |
| A schedule without a service identity? | not allowed: the server doesn't start. A run of the workflow that an admin starts by hand runs as the service identity too | Nobody starts a scheduled run, so it can't run as its starter ([decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow)) |
| What reads the expression, and the nights the clocks change? | the `cronsim` library, which follows Debian cron's rule for those nights | The nights the clocks change are the hard part, and `cronsim` follows a written rule with no dependencies of its own. `croniter` brings another package; a parser of our own would have to get the same nights right |
| Several instances? | not supported: no lock, and any instance beyond the first needs `SCHEDULER=off` | Each instance has its own database file, so a second one would start its own run for every slot. The server is one instance anyway, and a lock belongs with a move to a shared database |

**What would change it.** Moving to Postgres and several pods, as the scheduler is safe only with one instance. Before
the schedule was built, this was the case for going straight to an engine; what to do with the built scheduler then is
not decided. Approval pauses, which need waits of days, reminders and expiry: then do the engine comparison before
building them. A first team that works only in Slack, with a workflow that needs nobody's personal rights: then Slack
goes before webhooks.

---

## Earlier decisions

These were made while the proof of concept grew into the platform, in pull requests #1 to #12. Each reason below is
taken from the code, the docs or that history; where none was written down, the section says so.

### 5. One repo, grown from the proof of concept

**Question.** Start the platform afresh, or grow it from the proof-of-concept chat?

**Decision.** Grow it in this repo from the proof of concept, with the server and the pages in one image.

**Why.** The research report that set the first slice ("ask as yourself") recommended building it on the existing proof
of concept, and testing against stand-ins because no live system is reachable (pull request #5's context). The pages are
in the server's image because the vibe environment deploys one image per repo (decision G13 in the AI adoption repo's
decision log, still the case on 2026-12-18; see the [README](../README.md#deployment)). Why the
report preferred growing the proof of concept over a fresh start: **reason not recorded** in this repo.

**Options considered.** A fresh repo, or a second app with its own image. The second is ruled out by the vibe
environment as long as G13 holds. A fresh repo: **reason not recorded**.

**What it commits the team to.** The repo was rebuilt from a redacted export, so the lockfiles, the registry config and
the GitLab component path must be restored before the image can be built ([operations](operations.md#what-cant-be-built-from-this-repo-yet)).
The server and the pages ship together.

**What would change it.** The vibe environment allowing more than one image per repo, for the pages.

### 6. Layers as subpackages, with `use_cases/` beside them

**Question.** How is the code laid out so that projects can add work without changing the platform?

**Decision.** One Python package, `agent_chat`, with a subpackage per layer (`entrypoints`, `identity`, `run`, `context`,
`gateways`) over a shared `core`. The split also made a `connectors` package, kept empty, which
[decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways) removed. A top-level `use_cases/` folder holds
one package per project, imported when the server starts. A use case imports only what `agent_chat.run` and
`agent_chat.gateways` name in `__all__`.

**Why.**

- **A project adds a folder and changes nothing in the platform** (pull requests #10 and #11, and
  [use cases](../use_cases/README.md)). What it may use from the platform is a short, reviewed list, and anything more is
  a platform change reviewed on its own.
- **The layers make the import rules checkable.** Each layer's `__init__.py` says what it may import, and
  [`test_layers.py`](../apps/agent-chat/tests/test_layers.py) fails when one loads a layer it may not.
- `core` is a package rather than the package root, "so that the root holds only `main.py` and the rule 'core imports no
  layer' has a place to live" (commit `51f260d`).
- The layer folders and `use_cases/` follow a layout proposed for the platform. The owner asked for both, after a first
  plan had only `use_cases/` (pull request #11's context).

**Options considered.** `use_cases/` alone, over the flat package: dropped at the owner's request, as above. Separate
packages or services per layer: **reason not recorded**.

**What it commits the team to.** The import rule for use cases is a convention checked in review: nothing stops a use
case from importing a platform module directly. A use case runs inside the server with all its rights, so it is reviewed
like platform code. Two tangles were left in the split: `identity` and `gateways` name `run`'s agent definitions for type
checking, and `run/loop.py` still opens the model gateway's connection itself.

**What would change it.** Not recorded. One limit is: use cases share a process, so a key per workflow does not keep one
use case's credentials from another's code ([decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow)).

### 7. Agents are reviewed definition files

**Question.** Where is an agent defined: in code, in the database, or in files?

**Decision.** One YAML file per agent in [`agents/`](../agents), read and checked once at startup. A bad file or a
missing variable stops the server. Admins may still edit an agent's prompt and routing description at
`/admin/prompts`; the file's text is the default.

**Why.** "Adding or changing an agent is a pull request on those files, so it is reviewed like code"
([agents](agents.md)). The files also give Security a list of every agent, its tools and its model, served at
`GET /api/agents` (pull request #9). Stopping at startup means a mistake shows at once and names the file and field,
instead of failing a person's turn later.

**Options considered.** The dataclasses in `definitions.py` that the files replaced: an agent was code, with no list of
agents for Security (pull request #9). No other option is recorded.

**What it commits the team to.** A new agent or a changed key or tool prefix is a pull request and a deploy. The file is
not all an agent is told: admins can change its prompt without review, and the inventory shows that a saved version is
in effect ([security review](security-review.md#known-gaps), gap 10). A use case's agents are meant to live in its folder,
but the server reads agents only from `agents/` for now.

**What would change it.** Not recorded.

### 8. A hand-written workflow runner, with no engine yet

**Question.** Run workflows on a durable-execution engine, or on a small runner written here?

**Decision.** A runner written here ([`run/workflows.py`](../apps/agent-chat/src/agent_chat/run/workflows.py)): ordered
async steps, each attempt a row in `steps`, retries with backoff and a time limit per step, resumed from the first
unfinished step after a restart, with idempotency keys for starts and steps. It added no dependencies (pull request
#10). The module's own first lines name the few names the rest of the app uses, "which is what a durable-execution
library would have to provide in its place", so it can be replaced.

**Why.** **Reason not recorded** for choosing a runner over an engine. What is recorded: the run record was built
because "schedules, retries and approval pauses depend on" it (pull request #10's context), and the runner was written
with its replacement in mind, as above.

**Options considered.** A durable-execution engine: not recorded why it lost. The layer proposal points to an engine
comparison in an earlier research report, outside this repo, to be done before approval pauses are built.

**What it commits the team to.** One pod: the old process must stop before a new one starts, as a starting server
resumes every unfinished run. A step that was cut short runs again from its beginning, so a step with an effect elsewhere
must send its idempotency key or check first ([after a restart](architecture.md#after-a-restart)). The runner grew
with the layer decisions: settings copied onto each run, a service identity, gateway tool calls traced per attempt,
and the scheduler with its `cronsim` dependency ([decisions 1 to 4](#layer-decisions)). The scheduler adds a second
reason for one pod: two instances would each start a run for every slot.

**What would change it.** Approval pauses (waits of days, reminders, expiry), or more than one pod.

### 9. The token naming the person is off by default

**Question.** When a person asks, does the gateway see the person, or the agent's service account?

**Decision.** By default the agent's service account key (`MCP_GATEWAY_CREDENTIAL=service-key`). The platform can sign a
5-minute token naming the person (`person-assertion`), with no fallback to the service key when the gateway refuses it.
That mode is built and off.

**Why.** "The default stays the fixed keys, until the gateway accepts assertions" (commit `009abed`). Acting for a named
user is designed and not built at the gateway (**Handoff, not verified**), and the token's format is not yet agreed with
the gateway's owners ([identity](identity.md#what-the-gateway-must-do)). Why a refusal never falls back to the service
key is stated as a rule without a reason: **reason not recorded**.

**Options considered.** On by default: ruled out by the reason above, as the gateway doesn't accept the token yet. Fixed
keys only, with no token: the "ask as yourself" slice that the research report recommended first is built around the
token naming the person (pull request #7's context).

**What it commits the team to.** Until it is on, everyone on the allowlist gets the same data, and the gateway's log
can't tell people apart ([security review](security-review.md#known-gaps), gap 2). So the allowlist must stay as small
as the data requires ([decision 10](#10-an-allowlist-in-the-app-decides-who-may-sign-in)). Agreeing the format and
trying it on the first real run is open.

**What would change it.** The gateway accepting the token. Then it becomes the default for people.

### 10. An allowlist in the app decides who may sign in

**Question.** Who may sign in, once sign-in moved from a password list to OpenID Connect?

**Decision.** Only people whose email is on `OIDC_ALLOWED_EMAILS`, or whose domain is exactly `OIDC_ALLOWED_DOMAIN`.
With neither set, nobody can sign in, and the server warns at startup. The list is checked on every request.

**Why.** The password list (`APP_USERS`) had also been the allowlist; once it was gone, a review found that everyone the
provider accepted could sign in, with nothing warning about it (pull request #5's review). The fix made the list
fail closed. It matters because in the default gateway mode, everyone on the allowlist can see everything the agents'
service accounts can read ([identity](identity.md#who-may-sign-in-and-who-may-ask)). Checking it on every request makes
removal take effect at the person's next request, rather than when the 12-hour session ends.

**Options considered.** Leave it to the provider's assignment of the app: the first version did, with an optional domain
(commit `bdcf9bf`). It lost to the fail-closed list for the reason above. Groups from the sign-in token: not available
until the real provider is shown to send them.

**What it commits the team to.** A list of emails in settings, changed by a restart. Removing someone only at the
provider takes up to 12 hours. Rights go by email, so a reused address inherits the old one's conversations and runs.

**What would change it.** The token naming the person being live (then rights come from the gateway), or groups from the real
provider.

### 11. Only a conversation's owner may ask in it

**Question.** May an admin, who can read every conversation, also ask in someone else's?

**Decision.** No. Only the owner may ask; an admin gets `403`, anyone else `404`. An admin who wants to follow up starts
their own conversation.

**Why.** "Only the owner may ask, because the answers come with the rights of whoever asks" ([identity](identity.md#conversations)).
A review of the token naming the person found the leak: with the token on, an admin asking in Bo's conversation would get rows
under the admin's rights, stored in Bo's conversation and trace, which Bo can read even if the gateway would refuse him
(pull request #7's review). With shared service keys everyone had the same rights, so the token is what made it a leak.

**Options considered.** Let admins ask, as before: the leak above. No other option is recorded.

**What it commits the team to.** Nothing beyond the rule; it holds in both gateway modes.

**What would change it.** Not recorded.

### 12. Each API key has its own gateway credential

**Question.** When a program asks through the tool API, whose data access does it use?

**Decision.** Its own: each name in `API_KEYS` maps to a gateway service account key under the same name in
`API_GATEWAY_KEYS`, used for every domain agent. Without one, a run that needs an agent ends with an error. Programs
don't get the apps data agent, which can't carry their identity.

**Why.** "Turns from the tool API used the agents' gateway keys, so a program borrowed their data access" (commit `1356b3c`). The research report's finding was that a
program's turns lose the person entirely, so a program's runs should be treated as the program's own service identity,
with its own grants at the gateway (pull request #6's context).

**Options considered.** Keep borrowing the agents' keys: a program gets every agent's data and the gateway can't tell it
from people's turns. No other option is recorded.

**What it commits the team to.** A gateway service account per program before it is deployed. An API key doesn't expire,
and revoking it is a restart. It is the model for the workflows' service identities
([decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow)).

**What would change it.** Machine credentials at the gateway that replace fixed keys.

### 13. In the news use case, one item's failure is not the run's

**Question.** In [`partnerships_news`](../use_cases/partnerships_news/README.md), when one company's search or one
article's verdict can't be had, does the run fail?

**Decision.** No. A reply that can't be read, or a request refused with HTTP 400 or 422 (as a content filter does), gets
one more try. After that the item is set aside, the article as `unclassified` and the company in `not_searched`, and the
run goes on, even when that was its only item. Any other failure of a model call (no connection, a timeout, 401, 402,
404, a 5xx) is the service's or the setup's: it fails the attempt, the platform tries the step again, and if it lasts the
run fails with an error that names the cause. Wrong parameters, or no news source configured, fail the run in its first
step.

**Why.** From the review rounds of pull request #12:

- One unreadable search reply failed the whole step, whose three attempts are shared by up to 25 companies, so a few odd
  replies delivered nothing for anyone and a new run repeated every search already paid for. `classify` already set an
  odd article aside "so that one odd reply does not fail the run".
- Telling a failing service apart by "every item was refused" also failed a run with a single, refused article. One
  refusal can't tell the two apart, so a refusal is now always the item's.
- A setup error (a model id that doesn't exist, no credit) returned 404 or 402 for every item, which made a run
  `succeeded` with nothing in it. The master list app reads `succeeded` as "read the output", so a broken setup would
  have looked like a quiet week. Those now fail the run.

**Options considered.** Fail the step on any item's failure: lost every other company's work. Fail only when every item
was refused: failed small runs, as above.

**What it commits the team to.** A caller must read the counts, `unclassified` and `not_searched`, not only the status.
The reason for a company not searched is in the server's log. Since pull request #15, the model calls a step makes are
also in the run's trace (`GET /api/runs/<id>?trace=true`), with each refusal or unreadable reply.

**What would change it.** Not recorded.

---

## Built, and what is left

All four layer decisions are built, and the rest of the docs describe them.

| What | From | Layers | Pull request |
|---|---|---|---|
| The settings reader over a use case's files, and `context` on the run | [Decision 3](#3-a-workflows-settings-live-in-its-use-cases-folder-for-now) | `context`, `run` | #14 |
| A service identity per workflow; "started by" apart from "runs as"; who may start which workflow; the list of workflows | [Decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow) | `identity`, `run`, `entrypoints` | #16 |
| `call_tool` for workflow steps, with the run's identity, an idempotency key and a trace | [Decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways) | `gateways`, `run` | #15 |
| Removing the `connectors` package, its row in `test_layers.py` and its mentions in the docs | [Decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways) | none left | #15 |
| The schedule: a `schedule` trigger, the scheduler in `run`, one run per slot, rules for missed and overlapping slots, a switch per schedule, the record of every slot | [Decision 4](#4-the-schedule-clock-lives-in-this-server) | `run`, `entrypoints` | #17 |

What the decisions commit the team to and is not done:

- **A retention job.** Nothing is cleaned up: runs, their step traces, and the records of slots and switches stay
  ([decision 4](#4-the-schedule-clock-lives-in-this-server), [security review](security-review.md#known-gaps), gap 1).
- **Telling someone when a scheduled run fails.** Admins can list the failed ones; nothing alerts anyone until Slack
  can ([gap 18](security-review.md#known-gaps)).
- **Gateway accounts.** The gateway's owners issue one identity per workflow, and Security checks what each is granted
  ([decision 2](#2-unattended-work-runs-as-one-service-identity-per-workflow), gap 17).
- **The list of connectors** for the gateway's owners, and what workflows need from each
  ([decision 1](#1-use-case-code-reaches-systems-only-through-the-gateways)).
- **Settings in business-context-service**, once a team that doesn't use git must edit its values
  ([decision 3](#3-a-workflows-settings-live-in-its-use-cases-folder-for-now)).

## Open questions

- **The handoff's statements need confirming.** Decisions 1 and 2 lean on what the handoff says about the MCP gateway.
  Ask its owners whether workflows can each get their own identity, and how long a new connector takes.
- **The first real run.** Everything was tested against stand-ins only. Before more is built, what exists should run once
  against the real sign-in provider and the real MCP gateway with service keys
  ([the checklist](operations.md#first-run-against-the-real-systems)), which first needs the lockfiles and registry config
  this repo lacks.
- **The format of the token naming the person** is still to be agreed with the gateway's owners, and their side is not built yet
  (**Handoff, not verified**).
- **When to stop growing the hand-written runner.** The schedule was a small addition; approval pauses are not. Do the
  engine comparison before building them.
- **Which connectors first.** A list for the gateway's owners of the connectors the first use cases need. Slack and web
  fetch unblock the most (**Handoff, not verified**).
- **Machine credentials.** MCP has an extension for machine credentials, meant for background services, that could later
  replace a fixed key per workflow. Its maturity is not stated.
- **Slack.** Whether a Slack user id proves a person, which Security has to rule on before Slack can be an entry point
  for people.
- **Assumptions behind the order.** The platform stays one pod in the vibe environment, which the scheduler now relies
  on, and load stays at tens to low hundreds of runs a day.
