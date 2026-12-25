# Operations

Running, testing and checking the platform. Every setting is in [configuration.md](configuration.md).

## Run it locally

The server needs [uv](https://docs.astral.sh/uv/), which can install Python 3.14 itself.

```bash
cd apps/agent-chat
cp .env.example .env.local     # then fill it in
uv run --env-file .env.local agent-chat     # http://localhost:3000
```

In `.env.local`, change at least these from the example:

- `SESSION_SECRET`: any long random string.
- `DATA_DIR=./data`: the example's `/data` is for the container.
- `OIDC_*`: a registration at a real provider, with `OIDC_REDIRECT_URL` set to a localhost address it knows. There is no
  sign-in without a provider.
- `OIDC_ALLOWED_EMAILS` or `OIDC_ALLOWED_DOMAIN`: otherwise nobody can sign in, and the log says so at startup.
- `MCP_KEY_*`: the server doesn't start without a value for each agent. Any text will do until you need data.
- `NEXOS_*` and the other `MCP_*`: needed to get answers, not to start the server. Two exceptions stop it: a
  `NEXOS_APPS_AGENT_ID` without `NEXOS_AGENT_API_KEY`, and an `MCP_GATEWAY_CREDENTIAL` that is neither `service-key`
  nor `person-assertion`.
- `SCHEDULER=off`, unless you mean to try a schedule: then nothing starts by itself.

The pages need Node 24, pnpm 10.17.0 and access to the private UI registry:

```bash
cd apps/agent-chat-ui
pnpm install
pnpm dev       # http://localhost:5173, using the server on port 3000
pnpm mock      # or without a server: only the business context page, with made-up products
```

With `pnpm dev`, sign in through port 5173: set `OIDC_REDIRECT_URL=http://localhost:5173/api/login/callback`. Without
the pages built, the server still runs and the tool API works, but opening a page fails.

## Run the tests

```bash
cd apps/agent-chat
uv run pytest
```

They need no settings and no network beyond installing the packages. The sign-in provider, the models, the gateway and
business-context-service are stand-ins that the tests start on localhost
([`standins.py`](../apps/agent-chat/tests/standins.py)).

`uv run` writes a `uv.lock`. Don't commit that one: the original lockfile is to be restored (see below).

The pages' tests are `pnpm test` and `pnpm typecheck` in `apps/agent-chat-ui`, once `pnpm install` works.

## The GitHub check

[`server-tests.yml`](../.github/workflows/server-tests.yml) runs the server's tests on every pull request and every push
to `main`. It doesn't test the pages or build the image. Until the lockfile is back, it installs the newest package
versions that `pyproject.toml` allows, so a new release of a package can break it without a change here.

## What can't be built from this repo yet

This repo was rebuilt from a redacted export. The lockfiles, the private registry's configuration, the GitLab component
path and the apps data agent's id must come from the original repo before the image can be built and deployed: the list,
and what each one blocks, is under [Status](../README.md#status) in the README. The private registry must also be
reachable from where the pages and the image are built.

## First run against the real systems

Everything was tested against stand-ins only. Go through this in a test environment first, in this order.

**Start**
- [ ] The missing files are restored, and the image builds with its tests passing.
- [ ] There is exactly one pod, and `/data` is persistent. On a deployment the old pod stops before the new one starts.
      With a second pod, every [scheduled](architecture.md#schedules) run would start twice.
- [ ] The log has no "Nobody can sign in" warning.
- [ ] Any tool prefix that was set by variable is in the agent's file: see
      [migrating](agents.md#migrating-from-mcp_tool_prefix_).
- [ ] Every agent's key is set. Otherwise the server stops with "The agents can't be loaded" and the reasons.
- [ ] `/api/agents`, opened by an admin or one of `INVENTORY_READERS`, lists the agents you expect, with their real owner teams.

**Sign-in**
- [ ] The issuer matches the provider's discovery document exactly, including any last slash.
- [ ] Someone on the allowlist can sign in. If not, the log has a line starting with `Sign-in` that says why.
- [ ] The provider gives `email` and `email_verified: true`, in the ID token or at UserInfo.
- [ ] Someone who isn't on the allowlist is refused.
- [ ] Removing a signed-in person from the allowlist signs them out once the server has the new setting.

**Models and gateway, with the default service keys**
- [ ] A question to each domain agent gets an answer.
- [ ] The gateway accepts the MCP handshake. The client starts with `initialize`, not the newer protocol discovery.
- [ ] The agent span's `gatewayTools` lists the tools you expect, and only those.
- [ ] The usage log's `request_id` is the id of a span in the trace.
- [ ] A turn of over 15 seconds survives the proxy: the page reconnects and the answer completes.

**Workflows with a service identity**
- [ ] `/api/workflows`, opened by an admin or one of `INVENTORY_READERS`, lists the workflows you expect, each with its
      own service identity and variable.
- [ ] At the gateway, each of those accounts is granted only its workflow's tools.
- [ ] A run's record, at `/api/runs/<id>`, says who started it (`startedBy`) and names the service identity (`runsAs`).

**Tool API**
- [ ] Every name in `API_KEYS` has its own key in `API_GATEWAY_KEYS`.
- [ ] A call with each key works, and the gateway's log shows that program's service account.
- [ ] A long run returns `202`, and its `pollUrl` can be reached by the caller.

**A workflow that calls gateway tools**
- [ ] A run gets a tool's result, and the gateway's log shows the workflow's service account, or without a service
  identity that of the program that started it.
- [ ] The gateway accepts a session per tool call, and the calls of a whole run stay under its limit per key.
- [ ] A tool that the service account isn't offered fails the step at once, without another attempt, with a message
  that says so.
- [ ] A connector that writes keeps the `idempotencyKey` contract: see "Written once" under
  [the workflow runner](architecture.md#the-workflow-runner). A second call to the same tool with the key of a write
  that is done gets the first call's result, and nothing is written again.
- [ ] A write that failed can be retried with its key: the next call with it writes.
- [ ] A call that comes while a call with the same key is still writing doesn't write a second time.
- [ ] `GET /api/runs/<id>?trace=true`, as an admin, shows the call, and its span's id is the usage log's `request_id`.

**Other systems, if used**
- [ ] The apps data agent answers. This call has never been tried against the real agent.
- [ ] The business context page opens for one of the service's admins.

**Naming the person to the gateway**, only after the gateway's owners agreed on the format
([identity.md](identity.md#what-the-gateway-must-do))
- [ ] The gateway has the public key and the key id.
- [ ] With `MCP_GATEWAY_CREDENTIAL=person-assertion`, two people with different rights get different tools or data.
- [ ] Someone without rights is refused, and the gateway's log shows no call with the agent's service key.
- [ ] An agent run of over 5 minutes keeps working when its token is replaced.

## Joining a trace to the gateway's usage log

Every request to the gateway has an `X-Request-Id` header. Its value is the id of a span in the platform's trace.

```mermaid
flowchart LR
  subgraph platform["Platform trace (SQLite)"]
    turn["turns row<br/>id, owner, question"]
    agent["agent span<br/>id = A"]
    toolspan["gateway tool span<br/>id = B"]
    turn --> agent --> toolspan
  end
  subgraph gateway["Gateway usage log"]
    list["handshake, tool list<br/>request_id = A"]
    toolcall["tool call<br/>request_id = B"]
  end
  agent ---|"X-Request-Id: A"| list
  toolspan ---|"X-Request-Id: B"| toolcall
```

- A **tool call** carries its own span's id.
- **Everything else** on the connection (handshake, tool list, closing) carries the agent span's id.
- A **tool call from a workflow's step** has a connection of its own, and every request on it carries the id of the
  call's span, which is a row of `step_spans`.

From a usage-log row to the question behind it:

```bash
python -m sqlite3 /data/agent-chat.sqlite "
  SELECT t.owner, t.source, t.question, s.name, s.status, datetime(s.started_at / 1000, 'unixepoch')
  FROM spans s JOIN turns t ON t.id = s.turn_id
  WHERE s.id = '<request_id>'"
```

From a conversation to its gateway calls:

```bash
python -m sqlite3 /data/agent-chat.sqlite "
  SELECT s.id AS request_id, s.kind, s.name, s.status
  FROM spans s JOIN turns t ON t.id = s.turn_id
  WHERE t.conversation_id = '<conversation id>' AND json_extract(s.attrs, '$.requestId') IS NOT NULL
  ORDER BY s.started_at"
```

The conversation id is the last part of the `/c/<id>` or `/debug/<id>` address.

From a usage-log row to the workflow run behind it, when the first query finds nothing:

```bash
python -m sqlite3 /data/agent-chat.sqlite "
  SELECT r.id, r.name, r.runs_as, st.name, st.attempt, s.name, s.status, datetime(s.started_at / 1000, 'unixepoch')
  FROM step_spans s JOIN steps st ON st.id = s.step_id JOIN runs r ON r.id = st.run_id
  WHERE s.id = '<request_id>'"
```

Tool lists and tool calls also carry W3C trace context: `traceparent` in the MCP request's `_meta`. Its trace id is the
turn's id without dashes, or the run's for a workflow's step, and its parent id is the first 16 hex digits of the span's
id. The span's attributes have both values, as `requestId` and `traceparent`.

It isn't confirmed that the gateway writes the header to its usage log unchanged. The tests check only what this server
sends.

## Looking at runs

There is no page for runs yet. An admin can open `/api/runs` in the browser, with `?kind=workflow&status=failed` for
example, and `/api/runs/<id>` for one run with its steps. `/api/runs/<id>?trace=true` adds, to each attempt at a step,
the model and gateway tool calls it made, with what was sent and what came back. A program is refused the trace (`403`).
Or on the server:

```bash
python -m sqlite3 /data/agent-chat.sqlite "
  SELECT r.name, r.started_by, r.runs_as, s.name, s.attempt, s.status, s.error
  FROM runs r JOIN steps s ON s.run_id = r.id
  WHERE r.id = '<run id>' ORDER BY s.position, s.attempt"
```

When the server starts, its log has a line for each workflow run it resumes, and one with the reason for each it
doesn't.

The runs that a [schedule](architecture.md#schedules) started are at `/api/runs?trigger=schedule`, for admins. Each
has `scheduledFor`, the slot it is for, and `late`, whether it started
[late](architecture.md#schedules).
What became of every slot, also of those that got no run, is at `/api/workflows/<name>/schedule`, for admins: see
[what became of each slot](architecture.md#what-became-of-each-slot). The log has a warning for each late run, each slot
that was skipped because the last run was still going, and each gap of slots that got no run. Nobody is told when a
scheduled run fails: look at `/api/runs?trigger=schedule&status=failed`.

## Upgrading a deployment

What to do before deploying this version over an older one. A deployment that never ran an older one needs none of it.

- **Agents' files.** The `MCP_TOOL_PREFIX_*` variables are gone, and the server ignores them. If an environment set a
  prefix other than the file's, move it into the agent's file first: see
  [migrating](agents.md#migrating-from-mcp_tool_prefix_).
- **Programs' gateway keys.** `API_KEYS` keeps its format, but its keys used to borrow the agents' service accounts.
  Now each name in `API_KEYS` needs its own gateway service account, whose key is under the same name in
  `API_GATEWAY_KEYS`; without one, a program's question that needs an agent ends with an error. Before deploying,
  have the gateway's owners create an account for each program with the tools it needs, and set `API_GATEWAY_KEYS`.
  Programs also lose the apps data agent, which can't carry their identity.
- **The table of runs.** Nothing to do by hand. The first start of a version that records who started a run adds three
  columns to the table of runs and fills them in for the rows that are there, and the first start of a version with
  schedules adds two more columns and three tables. No row is lost: see [storage](architecture.md#storage).

## Everyday tasks

| Task | How |
|---|---|
| See why a turn failed | `/debug`, then the conversation. Admins see everyone's. |
| Delete someone's data | Delete their conversations, which also deletes the traces and the turns' runs. There is no bulk delete. Workflow runs are deleted one by one: see below. |
| Delete a workflow run | As an admin, once it is over: `DELETE /api/runs/<id>`, which takes its steps and the record of their calls along. There is no page for it yet; in the browser's console on one of the platform's pages: `await fetch('/api/runs/<id>', { method: 'DELETE' })`. Its idempotency key can then start a new run. |
| Start a workflow | `POST /api/workflows/<name>/runs` with an API key that the workflow names in `allowed_api_keys`, then `GET /api/runs/<id>` with the same key for the result: see [endpoints](architecture.md#endpoints). An admin, or a person the workflow names in `allowed_people`, starts one from the platform's own pages: there is no page for it yet, so in the browser's console, `await fetch('/api/workflows/<name>/runs', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' })`. |
| Give a workflow a service identity | Have the gateway's owners issue an account for the workflow, with only its tools. Declare the identity in the use case, set the variable it names to the account's key, and deploy: see [adding a use case](adding-a-use-case.md#4-decide-who-may-start-it-and-what-it-runs-as). |
| List every workflow, with what it runs as, who may start it and when it is next due | `GET /api/workflows` as an admin or one of `INVENTORY_READERS`: see [the inventory](agents.md#workflows). |
| Run a workflow on a schedule | Give it a service identity, declare `schedule=Schedule(...)` in the use case, and deploy: see [adding a use case](adding-a-use-case.md#4-decide-who-may-start-it-and-what-it-runs-as). Its first run is for the next slot after the deploy. |
| Stop the scheduled runs | All of them: set `SCHEDULER=off` and restart. The runs that are under way go on. One workflow's: see the next row. |
| Switch one workflow's schedule off or on | As an admin, `POST /api/workflows/<name>/schedule` with `{"on": false}` or `{"on": true}`. There is no page for it yet; in the browser's console on one of the platform's pages: `await fetch('/api/workflows/<name>/schedule', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{"on": false}' })`. No deploy or restart is needed, and a run that is under way goes on. Once it is on again, the newest slot that was skipped runs, late. |
| See why a scheduled run didn't happen | As an admin, `GET /api/workflows/<name>/schedule`: the [outcome](architecture.md#what-became-of-each-slot) of each slot, and who switched the schedule off or on. |
| The server doesn't start: "Workflow ... has a schedule and no service identity" | A scheduled run must run as the workflow's own account: declare a `service_identity`. Other messages name what is wrong with the schedule itself: the expression, or the timezone. See [schedules](architecture.md#schedules). |
| Run a second instance, for a test | Set `SCHEDULER=off` on it, and give it its own `DATA_DIR`. See [limits](architecture.md#limits-of-the-current-deployment). |
| The server doesn't start: "The service identity ... of the workflow ..." | The message says what is wrong: its variable is not set, or another workflow or an agent has the same variable or name. See [identity](identity.md#runs). |
| Let a program start the partnerships news | Add its key's name to `PARTNERSHIPS_NEWS_API_KEYS` and restart: see [the use case's settings](../use_cases/partnerships_news/README.md#settings). |
| Sign everyone out | Change `SESSION_SECRET` and restart. |
| Add a program to the tool API | Give it a gateway service account, then add its name to both `API_KEYS` and `API_GATEWAY_KEYS`. |
| Let a program's workflow runs call gateway tools | The same service account and `API_GATEWAY_KEYS` entry: at the gateway, grant it the tools that the workflow's steps call. |
| Add or change an agent | Edit its file in `agents/`, and set its variables before deploying: see [agents.md](agents.md#add-an-agent). |
| List every agent, with its owner, tools and model | `GET /api/agents` as an admin or one of `INVENTORY_READERS`: see [the inventory](agents.md#the-inventory). |
| The server doesn't start: "The agents can't be loaded" | The log names each file and field: see [what is checked](agents.md#what-is-checked-at-startup). |
| Back up the data | Use SQLite's own backup, not a copy of the file: recent writes may be in the `-wal` file beside it. |
