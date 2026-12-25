# internal-platform

The company's internal AI platform. It is one Python server, [`apps/agent-chat`](apps/agent-chat), that does AI work
for the company's people and programs:

- **a web chat**, where a signed-in person asks a question and an orchestrator passes it to data agents that query the
  company's data through the MCP gateway;
- **a tool API**, where a program asks the same agents with an API key;
- **workflows**: fixed jobs of several steps that a project adds in its own folder in [`use_cases/`](use_cases/README.md).
  A program or a person starts them, or a schedule does. Their runs survive a restart. The first use case is
  [partnerships news](use_cases/partnerships_news/README.md).

It signs people in with OpenID Connect, decides as whom each run acts, records every run, and reaches models only
through nexos.ai (the model gateway) and every other system only through the company's MCP gateway. Its pages are one
React app, [`apps/agent-chat-ui`](apps/agent-chat-ui), that the server serves as static files. Everything ships as one
Docker image.

Backend code is Python; only the pages are TypeScript.

## Status

This repo was **rebuilt from a redacted source export**, not cloned from the original. All of the server's code and
tests are here, but a few files and company values were left out, and nothing has run against a real system yet.

**Built, with tests that pass.** Sign-in with an allowlist, the web chat with its orchestrator, two data agents and one
agent hosted in nexos.ai, the tool API, traces of every turn, prompts that admins edit with versions, the pass-through
to business-context-service for its admin page, the record of every run, the workflow runner and its resuming after a
restart, settings files per workflow, a service identity per workflow, schedules, gateway tool calls from a workflow's
steps, the lists of agents and workflows for Security, and the first use case. `uv run pytest` in `apps/agent-chat`
runs 442 tests.

**Tested only against stand-ins.** The tests start fake versions of every outside system on localhost
([`standins.py`](apps/agent-chat/tests/standins.py)). None of the following has ever been called for real:

| System | What is still to be confirmed at the first real run |
|---|---|
| The sign-in provider | that it gives `email` and `email_verified`, in the ID token or at its UserInfo endpoint, and accepts the client secret with HTTP Basic. The log says why a sign-in was refused |
| The MCP gateway | the MCP handshake (the client starts with `initialize`, not the newer protocol discovery), the tool names and prefixes, what each service account can reach, how it refuses a tool, and that it passes `X-Request-Id` on unchanged to its usage log |
| The token that names a person to the gateway | everything: the claims and the shape of `act`, how the gateway gets the public key, clock difference. It is off by default, and the gateway's side isn't built ([what the gateway must do](docs/identity.md#what-the-gateway-must-do)) |
| nexos.ai | the model calls, a model that searches the web for the partnerships news, and the apps data agent, which is called the same way legal-monitor calls its agent but has never been tried |
| business-context-service | the pass-through to its admin page |
| The vibe environment | the image, the 15-second proxy, the persistent `/data` |

The full checklist for the first run is in [operations](docs/operations.md#first-run-against-the-real-systems).

**To restore from the original repository** before the image can be built and deployed:

| What | Why it is missing | Without it |
|---|---|---|
| `apps/agent-chat/uv.lock` | left out of the export | the image can't be built; the tests install the newest versions that `pyproject.toml` allows. The original lockfile predates the `cronsim` dependency: run `uv lock` once it is back |
| `apps/agent-chat-ui/pnpm-lock.yaml` | left out of the export | the image can't be built |
| `apps/agent-chat-ui/.npmrc` | left out of the export: the private registry's configuration | the pages' UI kit (Aurora ReactKit, a private package) can't be installed, so the pages can't be installed, tested or built, here or in the image |
| `PLACEHOLDER-GITLAB-PATH` in [`.gitlab-ci.yml`](.gitlab-ci.yml) | redacted: the GitLab group path of the shared build-image component | the GitLab pipeline can't publish the image |
| The value of `NEXOS_APPS_AGENT_ID` | redacted: the apps data agent's id in nexos.ai | the apps data agent stays switched off |

**Placeholders to confirm** with their owners: the `owner_team` of every agent in [`agents/`](agents) is
`PLACEHOLDER-OWNER-TEAM`, and their `data_classes` were written from the agents' descriptions, not by their owners.

**Reconstructed by hand** where the export had `[REDACTED]`, from the surrounding code and tests: the build secret's
file in the [`Dockerfile`](Dockerfile) (`/run/secrets/npm_token`), the `credentials: 'same-origin'` option of the fetch
in [`business-context/api.ts`](apps/agent-chat-ui/src/business-context/api.ts), and the made-up secrets and API keys of
the test fixtures.

## What is where

```
agents/                  one reviewed YAML file per agent: prompt, model, gateway key variable, tool prefix
apps/
├── agent-chat/          the server (Python, FastAPI): src/agent_chat/ and its tests/
└── agent-chat-ui/       the pages (React, TypeScript): chat, debug panel, prompts, business context
docs/                    how it works, why, and how to run it
use_cases/               one folder per use case: a project's own workflows; the first is partnerships_news
Dockerfile               one image: the server and the built pages, running the tests of both
.gitlab-ci.yml           publishes the image in the company's GitLab
.github/workflows/       runs the server's tests on every pull request
```

The server's package has one folder per layer:

```
apps/agent-chat/src/agent_chat/
├── main.py              the app, put together
├── entrypoints/         where requests come in: web chat, tool API, runs and workflows, sign-in, admin, pages
├── identity/            who is asking, and as whom the platform acts
├── run/                 doing the work: agents, the workflow runner, the scheduler, loading use cases
├── context/             business context: the pass-through, and a workflow's settings
├── gateways/            the MCP gateway and the model gateway: the only ways out
└── core/                settings, database, traces
```

What each layer may import, and a line on every module, are in [architecture](docs/architecture.md#layers).

## Run the server's tests

Needs [uv](https://docs.astral.sh/uv/). It uses Python 3.14 (from `.python-version`), and downloads it if the machine
doesn't have it.

```bash
cd apps/agent-chat
uv run pytest
```

The tests need no settings and no network beyond installing the packages from PyPI. They take about a minute and a
half.

`uv run` writes `apps/agent-chat/uv.lock`, as there is none in the repo yet. **Don't commit it**: the original lockfile
is to be restored (see [Status](#status)).

The same tests run on every pull request ([`server-tests.yml`](.github/workflows/server-tests.yml)) and when the image
is built.

## What works without company access

| You can | You can't |
|---|---|
| run the server's tests, which use stand-ins for every outside system | install, test or build the pages: their UI kit comes from the private registry |
| start the server locally with made-up agent keys (see [operations](docs/operations.md#run-it-locally)). It starts, and the tool API answers, though every answer is an error until nexos.ai is configured | sign in: that needs a registration at an OpenID Connect provider |
| read and change the code of the server and the use cases, with tests | get answers: the agents need nexos.ai and the MCP gateway, and their keys |
| | build the Docker image: it needs the lockfiles and the private registry |
| | read the earlier decision log, which is in another of the company's repositories |

## Reading order

| Read | To learn |
|---|---|
| 1. [Architecture](docs/architecture.md) | the parts, the layers, how a question becomes an answer, runs and workflows, schedules, what is stored |
| 2. [Identity](docs/identity.md) | who may sign in and ask, who the gateway sees, as whom a run acts |
| 3. [Design decisions](docs/design.md) | why it is built this way: each decision, the options that lost, and what is decided but not built |
| 4. [Use cases](use_cases/README.md), then [Adding a use case](docs/adding-a-use-case.md) | where a project's workflows go and what they may use, with the first use case as a walkthrough |
| 5. [Agents](docs/agents.md) | what an agent's file says, what is checked at startup, the lists of agents and workflows |
| 6. [Configuration](docs/configuration.md) | every setting, and registering the app at a sign-in provider |
| 7. [Operations](docs/operations.md) | running it, the first run against real systems, joining traces to the gateway's log, everyday tasks |
| 8. [Security review](docs/security-review.md) | what is trusted, the known gaps, and where to look first in the code |

[`apps/agent-chat-ui/AGENTS.md`](apps/agent-chat-ui/AGENTS.md) has the rules for the pages' code.

Comments in the code cite decisions by number, such as G13 or G32. They are the decisions of the proof of concept, in
the agentic stream's decision log of the AI adoption repo (2026-12-17, G1 to G34), which is outside this repo. The
platform's later decisions are in [design decisions](docs/design.md).

## Run it locally

The server and the pages, with a sign-in provider of your own. [Operations](docs/operations.md#run-it-locally) says
which settings to change.

```bash
cd apps/agent-chat
cp .env.example .env.local                # then fill it in
uv run --env-file .env.local agent-chat   # the server, http://localhost:3000

cd apps/agent-chat-ui                     # from the repo's root, in a second terminal; needs Node 24 and pnpm 10.17.0
pnpm install                              # needs the private registry
pnpm dev                                  # the pages, http://localhost:5173, using the server above
pnpm mock                                 # or, without a server: the business context page with made-up products
pnpm test && pnpm typecheck
```

## Deployment

The original repository lives in the company's GitLab, at a path redacted here (`PLACEHOLDER-GITLAB-PATH`), with the
`vibe-app` topic. The vibe app environment deploys **one image per repo** (decision G13 in the AI adoption repo's
decision log, still the case on 2026-12-18), so:

- the root [`Dockerfile`](Dockerfile) builds the server and the pages into one image, running the tests of both;
- [`.gitlab-ci.yml`](.gitlab-ci.yml) publishes the image on every commit to `main`, tagged with the short SHA;
- the app's address comes from the repo's name: `internal-platform.internal.example`;
- settings and secrets are GitLab CI/CD variables, listed in [configuration](docs/configuration.md); the only
  persistent path is `/data`;
- it runs as **one pod**: running turns are kept in memory, and a second pod would start every scheduled run a second
  time ([limits](docs/architecture.md#limits-of-the-current-deployment)).

The pages' UI kit comes from the private registry, read anonymously. If the registry ever wants a token, the pages'
build stage takes it as the optional build secret `npm_token`; the shared build-image component would then need a way to
pass `--secret`.

The business context page is the admin page of business-context-service, which is a separate service with its own repo.
The server passes `/business-context/api/` on to it (`BUSINESS_CONTEXT_URL`) and tells it who is asking
(`BUSINESS_CONTEXT_TOKEN`); the service's own `ADMINS` setting decides who may use the page. Uploads pass through this
server too, so its route must allow request bodies as large as the service's does.

Deploying over a version from before agent files, program gateway keys or service identities needs a few changes first:
see [upgrading a deployment](docs/operations.md#upgrading-a-deployment).
