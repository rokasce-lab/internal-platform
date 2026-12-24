# internal-platform

Monorepo for the AI adoption internal platform.

| App | What it is | URL |
|---|---|---|
| [`apps/agent-chat`](apps/agent-chat) | The server (Python, FastAPI). Agentic harness PoC: orchestrator → domain agents → MCP gateway; sign-in for every page | https://internal-platform.internal.example |
| [`apps/agent-chat-ui`](apps/agent-chat-ui) | All the pages, one React app (Aurora ReactKit) with one menu: chat, business context (`/business-context/`: products, builds, versions, and an editor of their text, except files uploaded via GitLab; for the service's admins), debug panel, agent prompts. Static files the server serves | same |

Decisions behind the PoC are in the AI adoption repo, agentic stream decision log (2026-12-17, grilling G1–G34).

Backend services are Python; only the pages are TypeScript.

## Documentation

| Page | What it answers |
|---|---|
| [Agents](docs/agents.md) | what an agent's file says, how to add one, and the list of all of them for Security |
| [Architecture](docs/architecture.md) | what the parts are, how the code is laid out in layers, how a question becomes an answer, what is stored |
| [Design decisions](docs/design.md) | what each layer owns and must not own, and why the platform is built the way it is: each decision, the options that lost, and what is decided but not built |
| [Use cases](use_cases/README.md) | where a project's own workflows go, what they may import, and how the server finds them |
| [Adding a use case](docs/adding-a-use-case.md) | a walkthrough with the first one, the partnerships news, as the example |
| [Identity](docs/identity.md) | who may sign in and ask, and who the gateway sees |
| [Configuration](docs/configuration.md) | every setting, the signing key, registering at a sign-in provider |
| [Operations](docs/operations.md) | running, testing, the first run against real systems, joining traces to the gateway's log |
| [Security review](docs/security-review.md) | what changed, what is trusted, known gaps |

## Rebuilt from an export

This repo was rebuilt from a redacted source export, not cloned from the original. The export replaced some values with
`[REDACTED]` and left some files out.

- **Reconstructed** from the surrounding code and tests: the build secret read in the `Dockerfile` (the
  `npm_token` secret's file, `/run/secrets/npm_token`); the `credentials: 'same-origin'` option of the fetch in
  `apps/agent-chat-ui/src/business-context/api.ts`; the test fixtures' secrets and API keys in
  `apps/agent-chat/tests` (made-up test strings in the formats the code parses).
- **Placeholders** for company values not known here: `PLACEHOLDER-GITLAB-PATH` (the GitLab group path of the shared
  build-image component in `.gitlab-ci.yml`, and of this repo above), and an empty `NEXOS_APPS_AGENT_ID` in
  `apps/agent-chat/.env.example`. The owner teams in [`agents/`](agents) are `PLACEHOLDER-OWNER-TEAM`, and the data
  classes there were written from the agents' descriptions: their owners should fill in and confirm them.
- **To restore from the original repo:** `apps/agent-chat/uv.lock` and `apps/agent-chat-ui/pnpm-lock.yaml` (the
  lockfiles; the `Dockerfile` needs both), `apps/agent-chat-ui/.npmrc` (the private registry's config, which the pages'
  install and the `Dockerfile` need), and the GitLab component path in `.gitlab-ci.yml`.

Until then, the server's tests run with `uv run pytest` (uv resolves the dependencies without a lockfile), but the pages
can't be installed, tested or built without the private registry, and the Docker image can't be built.

## Deployment (vibe app environment)

The repo lives at GitLab `PLACEHOLDER-GITLAB-PATH` (see [Rebuilt from an export](#rebuilt-from-an-export)) with the `vibe-app` topic. The vibe environment deploys **one image per repo**, so:

- the root [`Dockerfile`](Dockerfile) builds the server and the pages into one image, running the tests of both. The business-context page is the admin page of business-context-service, which stays a separate service: agent-chat passes `/business-context/api/` on to it (`BUSINESS_CONTEXT_URL`). People sign in here; agent-chat tells the service who is asking (`BUSINESS_CONTEXT_TOKEN`), and the service's `ADMINS` decides who may use the page. Uploads pass through here too, so this app's route must allow request bodies as large as the service's does;
- the pages' kit (Aurora ReactKit) comes from the private registry, read anonymously; if the registry ever wants a token, the pages' stage takes it as the optional build secret `npm_token` (the shared build-image component would need a way to pass `--secret`);
- [`.gitlab-ci.yml`](.gitlab-ci.yml) publishes the image on every commit to `main`, tagged with the short SHA;
- the URL comes from the repo name: `internal-platform.internal.example`.

A second app with its own image can't be deployed as a vibe app without changing this (decision G13; still the case on 2026-12-18), hence the pages inside agent-chat's image.

Configuration and secrets are GitLab CI/CD variables; see [`apps/agent-chat/.env.example`](apps/agent-chat/.env.example). The only persistent path is `/data`.

## agent-chat

```
Chat page (React, AI SDK's useChat)
  └─ server (FastAPI): orchestrator (routes only, calls agents in parallel)
       ├─ finance agent        ─┐  in-process; own gateway service account or the person's rights (tool API: the caller's account);
       ├─ nordsec-base agent   ─┴─ tools allowed by backend prefix → MCP gateway
       └─ apps-data agent (nexos.ai, over HTTP; people's turns only)
Models: nexos.ai, one model for every agent, unless its file names another.
```

The server's code is in layers, one folder each, and a project's own workflows go in [`use_cases/`](use_cases/README.md),
one folder per use case, which changes nothing in the server. The picture, what each layer may import, and where each
module of the earlier flat package went are in [architecture](docs/architecture.md#layers).

```
agents/                    the agents' files, one each
use_cases/                 one folder per use case; the first is partnerships_news
apps/agent-chat/src/agent_chat/
├── main.py                the app, put together
├── entrypoints/           where requests come in
├── identity/              who is asking, and as whom the platform acts
├── run/                   doing the work
├── context/               the business context
├── gateways/              the MCP gateway and the model gateway: the only ways out
└── core/                  settings, database, traces
```

| In `apps/agent-chat/src/agent_chat` | |
|---|---|
| `main.py` | the app: security headers, startup and shutdown, the routers |
| **`entrypoints/`** | |
| `chat.py` | asking a question: the page's stream and the tool API |
| `run_api.py` | reading and deleting the records of runs, starting a workflow |
| `sign_in.py`, `conversations.py`, `admin.py`, `pages.py` | signing in and out; conversations and traces; the lists of agents and workflows and the prompts, for admins; the pages' files |
| **`identity/`** | |
| `oidc.py`, `auth.py` | sign-in at the OpenID Connect provider; the session cookie and programs' API keys |
| `delegation.py` | the signed assertion that names the person to the MCP gateway |
| `credentials.py` | who started a run and what it runs as; which gateway key whoever asks, or whatever a run runs as, gets |
| **`run/`** | |
| `agents.py` | one turn: the orchestrator calling the domain agents and the external one |
| `loop.py` | one agent run: model call, tool calls, repeat |
| `runs.py` | chat turns that go on when the request is cut |
| `workflows.py` | fixed jobs of several steps, resumed after a restart; a step can keep its parts one by one, and call gateway tools as what its run runs as |
| `schedule.py`, `scheduler.py` | when a workflow runs by itself (a cron expression in a timezone), and the loop that starts those runs |
| `use_cases.py` | imports the use cases in [`use_cases/`](use_cases/README.md) when the server starts |
| `manifests.py` | loads and checks the agents' files in [`agents/`](agents): default prompts, gateway accounts, allowed tools |
| `inventory.py` | the lists of every agent and every workflow, for admins and `INVENTORY_READERS` at `/api/agents` and `/api/workflows` |
| `definitions.py` | the orchestrator's default prompt |
| `prompts.py` | the prompts as admins edited them at `/admin/prompts`, with versions |
| **`context/`** | |
| `business_context.py` | the pass-through to business-context-service |
| `workflow_settings.py` | a workflow's settings: files in its use case's folder, checked at startup, with a version that each run records |
| **`gateways/`** | |
| `mcp.py` | the connection to the MCP gateway and the tools an agent may use there; the call of a gateway tool for a workflow's step |
| `model.py` | one model call through nexos.ai, the call to an agent hosted there, and the plain model call for a workflow's step |
| **`core/`** | |
| `settings.py` | every setting, from environment variables |
| `messages.py` | the chat page's message format (the AI SDK's UI messages and stream) |
| `tracer.py`, `db.py` | traces of turns and of workflows' steps, conversations and runs in SQLite |

- **Sign-in:** at an OpenID Connect provider, for people on an allowlist in this app; with no allowlist set, nobody can sign in. Sessions last 12 hours. See [identity](docs/identity.md#signing-in).
- **Data access:** the agents reach the MCP gateway with service accounts by default. Naming the person to the gateway instead is optional and off by default. See [gateway credentials](docs/identity.md#gateway-credentials).
- **Tool API:** programs ask with `POST /api/agent` and an API key. See [entry points](docs/architecture.md#entry-points).
  - *Data access:* each name in `API_KEYS` needs its own gateway service account, whose key is under the same name in `API_GATEWAY_KEYS`. Without one, a run that needs an agent ends with an error.
  - *Migrating:* `API_KEYS` keeps its format, but its keys used to borrow the agents' accounts. Before deploying, create a gateway service account for each program with the tools it needs, and set `API_GATEWAY_KEYS`. Programs also lose the nexos.ai apps-data agent.
- **Traces:** every turn is stored with its full contents and shown at `/debug`: people see their own, `ADMIN_EMAILS` see all. Only its owner can ask in a conversation. They [join to the gateway's usage log](docs/operations.md#joining-a-trace-to-the-gateways-usage-log) by request id.
- **Agents:** one reviewed file each in [`agents/`](agents). A mistake in one, or a missing key, stops the server at startup. See [agents](docs/agents.md).
  - *Migrating:* the `MCP_TOOL_PREFIX_*` variables are gone. If an environment set another prefix, [move it into the agent's file](docs/agents.md#migrating-from-mcp_tool_prefix_) before deploying.
- **Runs:** every chat turn and workflow run is recorded with who started it, what it ran as, how it ended and what it used. Workflow runs also have their steps, and go on after a restart. See [runs and workflows](docs/architecture.md#runs-and-workflows).
  - *Service identities:* a workflow can declare its own account at the MCP gateway. Its runs then run as that, whoever started them; a workflow without one runs as its starter. A workflow can also name the people who may start it. `GET /api/workflows` lists every workflow for admins and `INVENTORY_READERS`. See [runs](docs/identity.md#runs).
  - *Migrating:* nothing to do by hand. The first start adds the columns that say who started a run to the table of runs, and fills them in for the runs that are there. See [storage](docs/architecture.md#storage).
  - *Schedules:* a workflow with a service identity can declare a schedule: a cron expression, a timezone and the parameters of its scheduled runs. The server then starts one run for each slot, as that identity. What became of each slot is recorded, and an admin can switch one schedule off and on without a deploy. `SCHEDULER=off` switches all of them off. See [schedules](docs/architecture.md#schedules).
- **Use cases:** a project's workflows live in their own folder in [`use_cases/`](use_cases/README.md), which the server imports at startup. The first is [partnerships news](use_cases/partnerships_news/README.md): a program hands over companies and reads back the news events worth the partnerships team's time. [Adding a use case](docs/adding-a-use-case.md) uses it as the example.
  - *For programs:* an API key can now read the runs it started, with their results (`GET /api/runs/<id>`).
- **Prompts:** admins edit them at `/admin/prompts`, with versions. See [prompt versions](docs/architecture.md#prompt-versions).
- **One pod only:** running turns are kept in memory, and a second pod would start every scheduled run a second time. See [limits](docs/architecture.md#limits-of-the-current-deployment).

### Run locally

Needs uv (Python 3.14), Node 24 and pnpm 10.17.0.

```bash
cd apps/agent-chat
cp .env.example .env.local   # fill it in; set DATA_DIR=./data, and OIDC_REDIRECT_URL to a localhost address the provider knows
uv run --env-file .env.local agent-chat   # the API, http://localhost:3000
uv run pytest

cd ../agent-chat-ui          # in a second terminal
pnpm install
pnpm dev                     # the pages, http://localhost:5173; their API is the server above
pnpm mock                    # or, without a server: http://localhost:5173/business-context/ with made-up products
pnpm test && pnpm typecheck
```

### Not yet confirmed

- **Sign-in provider:** sign-in is tested against a stand-in only. Check on the first run that the real provider gives `email` and `email_verified`, in the ID token or at its UserInfo endpoint; the log says why a sign-in was refused.
- **nexos apps-data agent:** [`model.py`](apps/agent-chat/src/agent_chat/gateways/model.py) calls it on the chat completions endpoint with the agent id as `model` and an agent-scope key in `X-Api-Key`, the same call legal-monitor makes. Not yet tried against the real agent.
- **Request ids:** that the gateway passes `X-Request-Id` on unchanged to the servers that write the usage log. The tests only check what this server sends.
- **Person assertions:** tested against a stand-in only. To agree with the gateway's owners: the claims and `act`'s shape; that one `jti` may come with many requests; that a session goes on when its assertion is replaced by a newer one for the same person; how they get the public key; how much clock difference they allow.
- **ToolHive handshake:** the MCP client skips the newer protocol discovery and starts with `initialize`. Check against the gateway on the first run.
