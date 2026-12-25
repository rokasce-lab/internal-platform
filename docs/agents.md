# Agents

Every agent that the orchestrator can call is defined in one YAML file in [`agents/`](../agents), at the top of this
repo. Adding or changing an agent is a pull request on those files, so it is reviewed like code. The orchestrator itself
has no file: it is part of the platform. The [inventory](#the-inventory) lists it too.

```mermaid
flowchart LR
  files["agents/*.yaml<br/>reviewed in a pull request"] -->|read once, at startup| check{"Every file valid, every variable it needs set?"}
  env["Environment variables:<br/>keys, ids"] --> check
  check -->|no| stop["The server doesn't start.<br/>The log names each file and field"]
  check -->|yes| loaded["Loaded agents"]
  loaded --> turn["Each turn: the agents of its entry point"]
  loaded --> list["GET /api/agents: the inventory, for admins<br/>and INVENTORY_READERS"]
  edits[("Prompt versions<br/>edited by admins")] -->|used instead of a file's text| turn
  edits -->|current version| list
```

## The fields

[`finance.yaml`](../agents/finance.yaml) is an example of a domain agent, and
[`apps_data.yaml`](../agents/apps_data.yaml) of an external one.

| Field | Meaning | Kind |
|---|---|---|
| `id` | the agent's name for the orchestrator, in traces and in prompt versions: lower-case letters, digits and `_`, starting with a letter, at most 64 characters, and not `orchestrator`. Don't change it later: saved prompt versions go by it | both |
| `label` | its name for people | both |
| `kind` | `domain`: run by this server, with tools from the MCP gateway. `external`: hosted elsewhere and called over HTTP | both |
| `owner_team` | who answers for the agent | both |
| `purpose` | what it is for, for reviewers. No model reads it | both |
| `routing_description` | what the orchestrator reads to decide when to call it. The default: admins can edit it | both |
| `entry_points` | whose turns are offered the agent: `web_chat` (people), `tool_api` (programs). An external agent can't have `tool_api`, because it can't carry the program's identity | both |
| `data_classes` | what kinds of data it can return, in free text | both |
| `instructions` | its prompt. The default: admins can edit it | domain |
| `model` | optional: a model id to use instead of `NEXOS_MODEL_ID` | domain |
| `gateway.key_env` | the variable with its service account key, `MCP_KEY_...`. Each agent has its own | domain |
| `gateway.tool_prefix` | it gets only the gateway tools whose names start with this: a backend's id and `_` | domain |
| `http.agent_id_env` | the variable with its id in nexos.ai. The agent is off while that is empty. Each agent has its own | external |
| `http.api_key_env` | the variable with the key to call it with. Agents may share one | external |

All are required unless marked optional. **Never put a secret in these files,** only the names of variables.

The external agent is called at `NEXOS_API_URL`, like the models. Its own prompt, model and tools are managed in
nexos.ai.

## What is checked at startup

The server reads the files once, when it starts, from `AGENTS_DIR`. If anything is wrong in any of them it doesn't
start, and the log lists every problem:

```
The agents can't be loaded:
/app/agents/crm.yaml: gateway.key_env: the environment variable MCP_KEY_CRM is not set
/app/agents/hr.yaml: tools: unknown field
/app/agents/finance2.yaml: id: already used in finance.yaml
/app/agents/sales.yaml: gateway.key_env: already used in finance.yaml
```

- A folder without any agent file: then the log says `There are no agent files (*.yaml) in ...` instead.
- A file that isn't valid YAML, or a field written twice.
- A missing, unknown or malformed field.
- An `id` that another file has.
- A `gateway.key_env` that another file has: two agents never share a service account.
- An `http.agent_id_env` that another file has: each external agent is its own agent in nexos.ai. They may share an
  `http.api_key_env`.
- A tool prefix that isn't a backend's id and `_`.
- A variable that isn't set: `gateway.key_env` for an agent with `web_chat`, unless `MCP_GATEWAY_CREDENTIAL` is
  `person-assertion`, which doesn't use it; and `http.api_key_env` for an external agent that is on.

Problems of variables are listed only for a file whose fields are all right. Only files directly in the folder that end
in `.yaml` or `.yml` are read. A changed file needs a restart, and in deployment a new image.

## Prompts edited by admins

`routing_description` and `instructions` are defaults. Once an admin has saved a version at `/admin/prompts`, the newest
version is used, and changing the file no longer changes what the agent is told. "Reset to the default" saves the file's
text of that moment as a new version. See [prompt versions](architecture.md#prompt-versions).

So the file alone doesn't say what an agent is told. The inventory says whether a saved version is in effect.

## The inventory

`GET /api/agents` lists the orchestrator and every loaded agent as JSON. It is for admins (`ADMIN_EMAILS`) and for the
people in `INVENTORY_READERS`, such as Security, signed in: anyone else gets `404`, and someone not signed in `401`.
`INVENTORY_READERS` gives no other right: those people can't see or edit prompts, or read other people's conversations
and traces. There is no page for it; open the address in the browser after signing in.

| Field | Meaning |
|---|---|
| `id`, `label`, `kind`, `ownerTeam`, `purpose`, `entryPoints`, `dataClasses` | as in the file. The orchestrator has the kind `orchestrator`, no owner team (`null`) and no data classes of its own |
| `enabled` | `false` for an external agent without an id: it is offered to nobody |
| `model` | the model in effect. `null` for an external agent, whose model isn't known here |
| `tools` | in words, which tools it has. For a domain agent: every gateway tool under its prefix that the gateway grants whoever asks |
| `toolPrefix`, `backend` | the prefix, and the gateway backend it stands for. `null` for an external agent and the orchestrator |
| `gatewayCredentials` | for each entry point, what the gateway gets (`mode`) and the variable it comes from (`variable`). Empty for the orchestrator, which never calls the gateway |
| `promptVersions` | for each of the agent's prompts (`instructions`, `description`, whichever it has), the saved version in effect, or `default` for the file's text |
| `manifest` | the path of its file on the server. `null` for the orchestrator |

The modes are `service-key`, `person-assertion` and, for an external agent, `own-identity`: see
[who the gateway sees](identity.md#who-the-gateway-sees). The list has names of variables, never values.

What it doesn't say:

- **The names of the tools.** Which tools a prefix gives depends on the gateway and on who asks. A trace's agent span has
  them, as `gatewayTools`.
- **That the owners agree.** `owner_team` and `data_classes` are what the file says; nothing checks them.

### Workflows

`GET /api/workflows` lists every registered workflow as JSON, in the order of their names, for the same people. What a
workflow is, and what a service identity is, is in [runs and workflows](architecture.md#runs-and-workflows) and
[identity](identity.md#runs).

| Field | Meaning |
|---|---|
| `name`, `version` | as the workflow was registered |
| `steps` | the names of its steps, in order |
| `serviceIdentity` | what every run of it runs as: the service identity's `name`, and the `variable` its gateway key is in. `null` without one: a run then runs as whoever started it |
| `schedule` | when the server starts a run of it by itself: the `cron` expression, the `timezone` it is read in, the `parameters` of those runs, and `nextDue`, the next slot in milliseconds since 1970. `nextDue` is `null` while the scheduler (`SCHEDULER`) or this schedule is switched off. `on` is whether this schedule is switched on, and `lastSwitch` when an admin last changed that (`changedAt`), for admins also who (`changedBy`); `null` if nobody has. What became of its slots is at [`/api/workflows/<name>/schedule`](architecture.md#what-became-of-each-slot), for admins. `null` for a workflow without a [schedule](architecture.md#schedules) |
| `mayStart` | who may start it: `admins` is always `true`, `peopleCount` is how many people it names and `apiKeys` the names of the API keys it names. For admins only, `people` has those people's emails |

It has names of variables, never values. It doesn't say which tools the gateway grants a service identity: that is set
at the gateway.

## Migrating from `MCP_TOOL_PREFIX_*`

`MCP_TOOL_PREFIX_FINANCE` and `MCP_TOOL_PREFIX_NORDSEC_BASE` are gone, and the server ignores them. The reviewed file
alone decides an agent's prefix. **Before deploying, an environment that set another prefix must move it into
`gateway.tool_prefix` in the agent's file;** otherwise the agent gets the tools of the file's prefix. Then delete the
variables.

## Add an agent

1. Have a gateway backend and, for people's turns with service keys, a service account that can read only what the agent
   needs.
2. Copy `agents/finance.yaml` to a new file and fill it in. Use a new `MCP_KEY_...` name.
3. Set the agent's variables in every environment **before** deploying: without them the server doesn't start.
4. Add them to [`.env.example`](../apps/agent-chat/.env.example) and to
   [configuration.md](configuration.md#mcp-gateway).
5. Open a pull request. The owner team should confirm the data classes.
6. After deploying, check the agent in the inventory, and ask it something.

The chat page's welcome text (`Chat.tsx`) names the domains too.
