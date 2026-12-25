# Configuration

All settings are environment variables, read by
[`settings.py`](../apps/agent-chat/src/agent_chat/core/settings.py). In deployment they are GitLab CI/CD variables; for local
runs, copy [`.env.example`](../apps/agent-chat/.env.example) to `.env.local`.

- **Default** is what the code uses when the variable is unset or empty. Where `.env.example` suggests something else,
  the table says so.
- **Required** settings are checked when they are first used, not at startup. The server starts without them, and the
  feature that needs them fails. The exceptions stop the server when it starts: a variable that the
  [agents' files](agents.md#what-is-checked-at-startup) name and that is not set, the gateway key of a workflow's
  [service identity](#use-cases), and a value of `SCHEDULER` or `MCP_GATEWAY_CREDENTIAL` that isn't one of those listed.
- The process reads its own environment, so a changed value needs a restart. According to `.env.example`, the vibe
  environment syncs variables into the container every 10 minutes; whether that restarts the process isn't settled here.
- Lists are separated by commas. In `name:value` lists the names ignore case, and a value can't contain a comma.

## App

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `SESSION_SECRET` | signs the session and sign-in cookies | required | **yes** | output of `openssl rand -base64 32` |
| `ADMIN_EMAILS` | people who see every conversation, trace and run, edit prompts, start workflows and delete their runs. They must be allowed to sign in too | none | no | `ana@example.com,bo@example.com` |
| `INVENTORY_READERS` | people who may also read the [lists of agents and workflows](agents.md#the-inventory), without any other admin right. They must be allowed to sign in too | none: admins only | no | `sam@example.com` |
| `API_KEYS` | the keys of programs, `name:key`, for the tool API, for starting the workflows that name the key and for reading the runs the key started | none: every program is refused | **yes** | `evals:<long random string>` |
| `API_GATEWAY_KEYS` | the gateway key of each program, by its name in `API_KEYS`: for its tool API turns, and for the gateway tools that the steps of workflow runs that run as the program call | none: programs get no data | **yes** | `evals:mcpk_...` |
| `APP_URL` | the app's public address, used in the tool API's `traceUrl` and `pollUrl` | `https://internal-platform.internal.example` | no | `http://localhost:3000` |
| `DATA_DIR` | the folder of the SQLite file | `./data`; `/data` in the image and `.env.example` | no | `/data` |
| `AGENTS_DIR` | the folder with the [agents' files](agents.md), read at startup | `../../agents`, from where the server is started; `/app/agents` in the image | no | `/app/agents` |
| `USE_CASES_DIR` | the folder with the [use cases](../use_cases/README.md), loaded at startup. A folder that isn't there means no use cases | `../../use_cases`, from where the server is started; `/app/use_cases` in the image | no | `/app/use_cases` |
| `SCHEDULER` | whether this server starts the runs of the workflows that have a [schedule](architecture.md#schedules): `on` or `off`. Anything else stops the server. With it on, the server must be the only instance: set `off` on any other one, and for a local run that should start nothing by itself | `on` | no | `off` |
| `HOST` | the address to listen on | `0.0.0.0` | no | `127.0.0.1` |
| `PORT` | the port to listen on | `3000` | no | `3000` |
| `UI_DIR` | the folder of the built pages, read at startup | `/app/ui` | no | `../agent-chat-ui/dist` |

`HOST`, `PORT` and `UI_DIR` aren't in `.env.example`, and `AGENTS_DIR`, `USE_CASES_DIR` and `SCHEDULER` are only in
comments there; you rarely need them.

## Use cases

A [use case](../use_cases/README.md) reads its own environment variables, which start with its name. Its README has the
list. Values that decide what its workflow delivers, such as a score to keep, are not environment variables: they are
[settings files](architecture.md#a-workflows-settings) in its folder.

| Use case | Variables | Where they are described |
|---|---|---|
| `partnerships_news` | `PARTNERSHIPS_NEWS_API_KEYS`, `PARTNERSHIPS_NEWS_SEARCH_MODEL` | [its settings](../use_cases/partnerships_news/README.md#settings) |

None of them is a secret, and all are empty by default: no program can then start the workflow, and a run that an
admin starts fails in its first step, because no search model is chosen.

A workflow that declares a [service identity](identity.md#runs) names one more variable of its use case's: the one with
that identity's gateway key. It is a **secret**, it is the workflow's alone, and the server doesn't start while it is
empty. No use case in `use_cases/` declares one yet; only the tests' workflows do. `GET /api/workflows` lists the variable of each that does.

When a workflow runs by itself is not configuration: its [schedule](architecture.md#schedules) is written in the use
case's code, and changes with a pull request and a deploy. Only `SCHEDULER`, above, is a setting.
An admin can switch one workflow's schedule off and on while the server runs.

## Sign-in

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `OIDC_ISSUER` | the provider's issuer, exactly as in its discovery document. A last slash counts | required | no | `https://login.example.com` |
| `OIDC_CLIENT_ID` | this app's id at the provider | required | no | `internal-platform` |
| `OIDC_CLIENT_SECRET` | this app's secret at the provider | required | **yes** | from the provider |
| `OIDC_REDIRECT_URL` | where the provider sends people back, as registered there | required; `.env.example` has the deployed address | no | `http://localhost:5173/api/login/callback` |
| `OIDC_ALLOWED_EMAILS` | people who may sign in, whatever their domain | none | no | `ana@example.com` |
| `OIDC_ALLOWED_DOMAIN` | one email domain whose people may all sign in, without its subdomains | none | no | `example.com` |

With both `OIDC_ALLOWED_*` empty, nobody can sign in.

### Register the app at a provider

1. Create a confidential web application that uses the **authorization code** flow. The platform always sends PKCE
   (`S256`).
2. Set the client authentication to **client secret with HTTP Basic** (`client_secret_basic`).
3. Register the redirect address: `https://<the app>/api/login/callback`. For local runs, add
   `http://localhost:5173/api/login/callback`, preferably in a separate test registration.
4. Allow the scopes `openid` and `email`.
5. Make sure the provider gives `email` and `email_verified: true`, in the ID token or at its UserInfo endpoint. Some
   providers send thin ID tokens without the email (Okta can, for example); UserInfo covers that.
6. Open `<issuer>/.well-known/openid-configuration` and copy its `issuer` value into `OIDC_ISSUER`, character for
   character.
7. If the provider can limit who may use the app, do that as well. The platform's allowlist applies either way.

The server must be able to reach the provider. A request to it fails after 3 seconds without progress: to connect, or
between two parts of the answer.

## Models

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `NEXOS_API_URL` | the nexos.ai API's address | `https://api.nexos.ai/v1` | no | `https://api.nexos.ai/v1` |
| `NEXOS_API_KEY` | the key for model calls | required | **yes** | from nexos.ai |
| `NEXOS_MODEL_ID` | the model of the orchestrator, of every agent whose file doesn't name another, and of a workflow step's model call that names no other | required | no | a model id from nexos.ai |

## MCP gateway

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `MCP_GATEWAY_URL` | the gateway's MCP endpoint | `https://mcp.internal.example/mcp` | no | `https://mcp.internal.example/mcp` |
| `MCP_KEY_FINANCE` | the finance agent's service account key | none: the server doesn't start | **yes** | `mcpk_...` |
| `MCP_KEY_NORDSEC_BASE` | the Nordsec base data agent's service account key | none: the server doesn't start | **yes** | `mcpk_...` |
| `MCP_GATEWAY_CREDENTIAL` | what the gateway gets in a person's turn: `service-key` or `person-assertion` | `service-key` | no | `person-assertion` |

The names of the `MCP_KEY_*` variables come from the [agents' files](agents.md#the-fields), and so do the tool prefixes.
The `MCP_TOOL_PREFIX_*` variables are gone: see [migrating](agents.md#migrating-from-mcp_tool_prefix_).

The `MCP_KEY_*` keys are for people's turns in `service-key` mode; in `person-assertion` mode the server starts without
them. Programs use `API_GATEWAY_KEYS` in both modes. With any other value of `MCP_GATEWAY_CREDENTIAL` the server doesn't
start.

### The token that names the person

These are needed only for `MCP_GATEWAY_CREDENTIAL=person-assertion`. Agree on the values with the gateway's owners
first: see [identity.md](identity.md#what-the-gateway-must-do).

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `MCP_ASSERTION_ISSUER` | the platform's client id at the gateway (`iss`) | required | no | `internal-platform` |
| `MCP_ASSERTION_AUDIENCE` | the gateway's name for itself (`aud`) | required | no | `mcp-gateway` |
| `MCP_ASSERTION_KEY` | the private signing key: the PEM text, or the path of a file with it | required | **yes, the most sensitive one** | `/run/secrets/assertion-key.pem` |
| `MCP_ASSERTION_KEY_ID` | the key's id (`kid`), by which the gateway finds the public key | required | no | `platform-2026-12` |

### Make the signing key

```bash
umask 077      # so that only you can read the key file
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out key.pem
openssl pkey -in key.pem -pubout -out key.pub.pem
```

1. Put the text of `key.pem` in the secret store as `MCP_ASSERTION_KEY`, with its line breaks. If the environment can't
   hold a multi-line value, mount a file and set its path instead.
2. Choose a key id and set `MCP_ASSERTION_KEY_ID`.
3. Give the gateway's owners `key.pub.pem` and the key id. Never send `key.pem`.
4. Delete the local `key.pem`.

Use a different key in each environment. It must be a P-256 key without a passphrase; tokens are signed with ES256.

**To replace the key:** give the gateway the new public key under a new id, change both settings here and restart, then
have the gateway drop the old key. The platform uses one key at a time, so the gateway must accept both during the change.

## Apps data agent

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `NEXOS_APPS_AGENT_ID` | the hosted agent's id in nexos.ai. Empty hides the agent. The real id was redacted from the export this repo was rebuilt from | none | no | an agent id from nexos.ai |
| `NEXOS_AGENT_API_KEY` | an agent-scope key, not the same as `NEXOS_API_KEY` | none: the server doesn't start if the agent's id is set | **yes** | from nexos.ai |

## Business context

| Variable | Meaning | Default | Secret | Example |
|---|---|---|---|---|
| `BUSINESS_CONTEXT_URL` | business-context-service, as this app reaches it | none: the page's API answers `503` | no | `http://localhost:8000` |
| `BUSINESS_CONTEXT_TOKEN` | the same value as the service's `PLATFORM_TOKEN` | none: the page's API answers `503` | **yes** | a long random string |

## Build secret

`npm_token` is an optional build secret of the [`Dockerfile`](../Dockerfile), for a private registry that wants a token.
It isn't a setting of the running app.
