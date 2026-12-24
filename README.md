# internal-platform

Monorepo for the AI adoption internal platform.

| App | What it is | URL |
|---|---|---|
| [`apps/agent-chat`](apps/agent-chat) | The server (Python, FastAPI). Agentic harness PoC: orchestrator → domain agents → MCP gateway; sign-in for every page | https://internal-platform.internal.example |
| [`apps/agent-chat-ui`](apps/agent-chat-ui) | All the pages, one React app (Aurora ReactKit) with one menu: chat, business context (`/business-context/`: products, builds, versions, and an editor of their text, except files uploaded via GitLab; for the service's admins), debug panel, agent prompts. Static files the server serves | same |

Decisions behind the PoC are in the AI adoption repo, agentic stream decision log (2026-12-17, grilling G1–G34).

Backend services are Python; only the pages are TypeScript.

## Rebuilt from an export

This repo was rebuilt from a redacted source export, not cloned from the original. The export replaced some values with
`[REDACTED]` and left some files out.

- **Reconstructed** from the surrounding code and tests: the build secret read in the `Dockerfile` (the
  `npm_token` secret's file, `/run/secrets/npm_token`); the `credentials: 'same-origin'` option of the fetch in
  `apps/agent-chat-ui/src/business-context/api.ts`; the test fixtures' secrets and API keys in
  `apps/agent-chat/tests` (made-up test strings in the formats the code parses).
- **Placeholders** for company values not known here: `PLACEHOLDER-GITLAB-PATH` (the GitLab group path of the shared
  build-image component in `.gitlab-ci.yml`, and of this repo above), and an empty `NEXOS_APPS_AGENT_ID` in
  `apps/agent-chat/.env.example`.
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
Models: nexos.ai, one model for every agent.
```

| In `apps/agent-chat/src/agent_chat` | |
|---|---|
| `oidc.py`, `auth.py` | sign-in at the OpenID Connect provider; the session cookie and the tool API's keys |
| `main.py` | the app: sign-in, conversations, traces, the pages' files |
| `chat.py` | asking a question: the page's stream and the tool API |
| `runs.py` | chat turns that go on when the request is cut |
| `definitions.py` | what the agents are: default prompts, gateway accounts, allowed tools |
| `prompts.py` | the prompts as admins edited them at `/admin/prompts`, with versions |
| `agents.py` | one turn: the orchestrator calling the domain agents and the external one |
| `delegation.py` | the signed assertion that names the person to the MCP gateway |
| `loop.py` | one agent run: model call, tool calls, repeat |
| `messages.py` | the chat page's message format (the AI SDK's UI messages and stream) |
| `tracer.py`, `db.py` | traces and conversations in SQLite |
| `business_context.py` | the pass-through to business-context-service |

- **Auth:** sign-in at an OpenID Connect provider, which is only configuration (`OIDC_*` in [`.env.example`](apps/agent-chat/.env.example)); then a signed session cookie for 12 hours with the person's verified email and the provider's id for them (`sub`). Only people on `OIDC_ALLOWED_EMAILS` or of `OIDC_ALLOWED_DOMAIN` may sign in, and nobody when neither is set: allow only those who may see what the agents can read. This is checked at every request, so someone taken out of these settings is signed out at their next one. Someone removed only at the provider keeps their session until it ends, up to 12 hours. By default agents reach the MCP gateway with service accounts (their own for people, the calling program's for the tool API), so the gateway audit sees only them; the app's trace is the record of who asked.
- **Asking as yourself** (`MCP_GATEWAY_CREDENTIAL=person-assertion`, off by default until the gateway supports it): for a signed-in person, agents send the gateway a JWT that names them instead of the service account key, so the gateway can apply that person's rights.
  - *Claims:* `iss` (this platform's client id), `sub` (the sign-in provider's id for the person), `email`, `aud` (the gateway), `iat`, `exp` (5 minutes after `iat`), `jti`, `act` (`client_id`: this platform; `sub`: the agent's id) and `run_id` (the turn's id). Signed with ES256, with a `kid`. **This format, the list of claims included, must be agreed with the gateway's owners and may change**; it is all in `delegation.py`.
  - *Use:* an assertion serves all of one agent run's requests until it has under a minute left, then a new one is made. Each agent run opens its own gateway session and reads its own tool list, so neither is ever shared between people.
  - *Refusal:* on a 403 the agent reports that the person has no access. On a 401 it reports that the gateway did not accept the platform's credential, which is a fault of the platform and not of the person's rights. It never falls back to the service account key.
  - *Not covered:* turns from the tool API have no person and use the calling program's service account key (an agent span's `gatewayCredential` says which was used), and the nexos.ai agent reaches the gateway under its own identity.
- **Tracing:** every turn is stored as a span tree (orchestrator, agents, model calls with tokens and latency, MCP tool calls with arguments and results, external agent calls). Step cards show in the chat; `/debug` shows the waterfall and full payloads. People see their own traces, `ADMIN_EMAILS` see all. Only its owner can ask in a conversation, as the answers come with the rights of who asks.
- **Joining traces to the gateway's usage log:** every request to the MCP gateway carries `X-Request-Id`, the id of the span it is made for: a tool call's own span, or the agent's span for the rest of the connection (handshake, tool list). So a usage-log row's `request_id` is a span's `id`. Tool calls and tool lists also carry W3C trace context (`traceparent` in the MCP request's `_meta`): the trace id is the turn's id without dashes, the parent id the first 16 hex digits of the span's. Both are in the span's attributes (`requestId`, `traceparent`).
- **Tool API:** `POST /api/agent` with `Authorization: Bearer <key from API_KEYS>` and `{ "message": "...", "conversationId": "optional" }` waits up to 10 s. If the run is done it returns `200 { status: "done", answer, runId, conversationId, traceUrl }` (or `status: "error"` with `error`). Otherwise it returns `202 { status: "running", pollUrl, ... }`: `GET` the `pollUrl` with the same key every few seconds until the status changes. This is because a proxy in the vibe environment cuts every request at ~15 s.
- **Tool API callers' data access:** each name in `API_KEYS` needs its own gateway service account, whose key is under the same name in `API_GATEWAY_KEYS` (`evals:mcpk_...`). Every domain agent uses it in that program's turns, so the gateway decides what the program may see and its audit shows which program asked. For a name without one, a run that needs an agent ends with `status: "error"` and says that the API key has no data access configured; the agents' own keys (`MCP_KEY_*`) are never used instead. The nexos.ai agent is not offered in tool API turns: it reaches the gateway under its own nexos identity and can't carry the program's.
  - *Agents without access:* when the gateway offers none of an agent's tools, to a program or to a person's turn, that agent is not run. The orchestrator is told there is no access to it and can still use the others.
  - *Migrating:* `API_KEYS` keeps its format, but its keys used to borrow the agents' accounts. Before deploying, create a gateway service account for each program with the tools it needs, and set `API_GATEWAY_KEYS`. Programs also lose the nexos.ai apps-data agent.
- **Long turns:** for the same reason, chat turns run on the server, apart from the request (`runs.py`). The browser reconnects to `GET /api/chat/<id>/stream` when a request is cut, and gets a replay plus live output. Stop calls `POST /api/chat/<id>/stop`. Runs are kept in memory, which needs the app to stay at one pod; a restart fails the running turns.
- **Prompts:** admins (`ADMIN_EMAILS`) edit every agent's prompt at `/admin/prompts`. Each save is a new version; a turn uses the versions current when it starts, and its trace records them. The defaults are in `definitions.py`; a changed default reaches only prompts with no saved version, so an edited prompt (or one reset to an earlier default) keeps its text until an admin edits it or resets it again.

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
- **nexos apps-data agent:** [`agents.py`](apps/agent-chat/src/agent_chat/agents.py) calls it on the chat completions endpoint with the agent id as `model` and an agent-scope key in `X-Api-Key`, the same call legal-monitor makes. Not yet tried against the real agent.
- **Request ids:** that the gateway passes `X-Request-Id` on unchanged to the servers that write the usage log. The tests only check what this server sends.
- **Person assertions:** tested against a stand-in only. To agree with the gateway's owners: the claims and `act`'s shape; that one `jti` may come with many requests; that a session goes on when its assertion is replaced by a newer one for the same person; how they get the public key; how much clock difference they allow.
- **ToolHive handshake:** the MCP client skips the newer protocol discovery and starts with `initialize`. Check against the gateway on the first run.
