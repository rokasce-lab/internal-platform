# Architecture

What the server does, and what happens between a question and its answer. Who is who at each step is in
[identity.md](identity.md); settings are in [configuration.md](configuration.md); how an agent is defined is in
[agents.md](agents.md).

## The parts

One Python server ([`apps/agent-chat`](../apps/agent-chat), FastAPI) does everything: it signs people in, serves the
pages, runs the agents and stores conversations and traces. The pages ([`apps/agent-chat-ui`](../apps/agent-chat-ui),
React) are static files that it serves.

```mermaid
flowchart LR
  person["Person's browser"]
  program["Program with an API key"]
  subgraph pod["agent-chat: one process, one pod"]
    web["Pages and web chat"]
    tool["Tool API"]
    orch["Orchestrator"]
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
```

Left out to keep it readable: the domain agents call the nexos.ai models too, and their work is also traced in SQLite.

| Outside system | What it is used for | Settings |
|---|---|---|
| OpenID Connect provider | signing people in | `OIDC_*` |
| nexos.ai models | every model call, through its OpenAI-compatible API | `NEXOS_API_URL`, `NEXOS_API_KEY`, `NEXOS_MODEL_ID` |
| MCP gateway | the data tools of the domain agents | `MCP_*`, `API_GATEWAY_KEYS` |
| Apps data agent | an agent hosted in nexos.ai, called over HTTP | `NEXOS_APPS_AGENT_ID`, `NEXOS_AGENT_API_KEY` |
| business-context-service | a separate service, whose admin page is served here | `BUSINESS_CONTEXT_*` |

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

**The list of agents.** `GET /api/agents` answers admins and `INVENTORY_READERS` with the orchestrator and every
loaded agent, as JSON: see [the inventory](agents.md#the-inventory).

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
apart from the request that started it ([`runs.py`](../apps/agent-chat/src/agent_chat/runs.py)):

- When the stream is cut, the page reconnects to `GET /api/chat/<id>/stream` and gets the whole turn again, then what is
  new. A finished turn can be replayed for 10 minutes.
- Closing the page doesn't stop the turn. The Stop button does, with `POST /api/chat/<id>/stop`.
- What was shown before a stop or an error is kept in the conversation.

## Traces

Every turn is stored as a tree of spans, with full inputs and outputs
([`tracer.py`](../apps/agent-chat/src/agent_chat/tracer.py)):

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

## Prompt versions

Admins edit the agents' prompts at `/admin/prompts`. Every save, reset or restore adds a new version, and the newest one
is in effect. A turn reads the prompts once, when it starts, and its trace records which versions it used.

The agents' defaults are in their files in [`agents/`](../agents), and the orchestrator's is in `definitions.py`.
Changing a default reaches only prompts that have no saved version.

## Storage

One SQLite file, `agent-chat.sqlite` in `DATA_DIR`. The tables are created at startup if they are missing; there is no
migration tool.

```mermaid
erDiagram
  conversations ||--o{ turns : "has"
  turns ||--o{ spans : "has"
  spans |o--o{ spans : "parent_id"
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
  prompt_versions {
    integer id PK
    text key "agent and field"
    text text
    text note
    text created_by
    integer created_at
  }
```

Times are milliseconds since 1970 (UTC). Deleting a conversation deletes its turns and spans. `parent_id` is not a
declared foreign key. `prompt_versions` has no link in the schema either: a trace names the versions in its attributes.

## Limits of the current deployment

- **One pod only.** Running turns are kept in memory and SQLite is a local file. A second pod wouldn't know the first
  one's turns or conversations. Scaling out needs a shared store for both.
- **A restart ends running turns.** They are marked as failed, with "the server restarted during this turn".
- **`DATA_DIR` must be persistent.** In the vibe environment only `/data` is.
- **Nothing is cleaned up.** Conversations and traces stay until someone deletes the conversation.
- **One image per repo.** The vibe environment deploys one, so the server's image also holds the pages.
