# Security review guide

A short guide for reviewing the identity changes and the agents. The full descriptions are in [identity.md](identity.md)
and [agents.md](agents.md).

## What changed

| Area | Before | Now | Code |
|---|---|---|---|
| Sign-in | a list of passwords in the app | OpenID Connect, plus an allowlist in the app | `identity/oidc.py`, `identity/auth.py` |
| Tool API's data access | borrowed the agents' service accounts | each API key has its own gateway account, or no data | `identity/credentials.py` |
| Naming the person to the gateway | not possible | optional signed token per person, **off by default** | `identity/delegation.py` |
| Tracing gateway calls | no shared id | `X-Request-Id` on every gateway request | `gateways/mcp.py` |
| What the agents are | defined in the code | one reviewed file each in `agents/`, checked at startup | `run/manifests.py` |
| Record of runs | only traces of chat turns | every turn and workflow run, with who started it and what it ran as | `core/db.py`, `run/workflows.py`, `entrypoints/run_api.py` |
| What a workflow runs as | whoever started it | its own service identity if it declares one, with its own gateway key; else whoever started it | `identity/credentials.py`, `run/workflows.py` |
| Who may start a workflow | admins, and the programs it names | also the people it names | `run/workflows.py`, `entrypoints/run_api.py` |
| What a workflow's step can reach | models, with the platform's key. Other systems were to get clients in the platform, each with its own credential | models, and the MCP gateway's tools as what the run runs as. A use case opens no connection of its own: [one way out](architecture.md#one-way-out) | `gateways/mcp.py`: `call_tool`; `run/workflows.py`: `StepContext.call_tool` |
| Record of a step's calls | none | every model and gateway tool call, with the attempt that made it | `core/tracer.py`: `StepTracer` |
| Unattended runs | none: someone started every run | a workflow can declare a schedule. The server starts its runs, each as the workflow's service identity, which it must have. An admin can switch a schedule off and on, and what became of each slot is recorded | `run/schedule.py`, `run/scheduler.py`, `entrypoints/admin.py` |

## The lists of agents and workflows

`GET /api/agents` lists the orchestrator and every agent the running server has loaded: its owner team, purpose, model,
tools (by prefix and backend), data classes, entry points, the credential the gateway gets, and whether an admin's prompt
is used instead of the file's. It has no secrets. Admins can read it, and so can the people in `INVENTORY_READERS`, who
get no other admin right: put reviewers there. The fields, and what the list can't tell, are in
[agents.md](agents.md#the-inventory).

`GET /api/workflows`, for the same people, lists every registered workflow: its version and steps, who may start it
(the people's emails for admins only, how many there are for the others), and the service identity that its runs run
as, with the variable its key is in. A workflow without one runs as whoever starts it. For a workflow that runs by
itself, it has the schedule, the parameters of the scheduled runs, when the next one is due, and whether an admin has
switched the schedule off (who did, for admins only). This list has no secrets either.
Check it against the accounts that the gateway's owners issued: one for each workflow with a service
identity, granted only that workflow's tools.

## What the design trusts

- **The token signing key can name any person.** Whoever holds `MCP_ASSERTION_KEY` can make a valid token for anyone the
  gateway knows. Keep it in the secret store, use a different key per environment, and limit who can read it. At the
  gateway, limit what this issuer may do: only this audience, only short lifetimes, and only the people it should serve.
- **`SESSION_SECRET` can sign in as anyone on the allowlist,** admins included. In `person-assertion` mode, a forged
  session also gets that person's rights at the gateway.
- **The platform's process holds every credential.** Someone who can run code in the pod, or read its environment, has
  all of the keys above and the stored traces.
- **A use case is code in that process.** Every folder in [`use_cases/`](../use_cases/README.md) is imported when the
  server starts, and runs with all of its rights. Review one like the platform's own code. The first is
  [`partnerships_news`](../use_cases/partnerships_news/README.md): it calls models with the platform's key
  (`gateways.complete`), and puts text from the web in front of a model, from whose reply it takes only a type from a
  fixed list, a number and one line of text.
- **That a use case goes out only through the gateways is a rule for review, not something the server enforces.** A
  step is given `complete` and `context.call_tool`, and nothing stops its code from opening a connection of its own.
  The rule keeps other systems' credentials out of the process: [one way out](architecture.md#one-way-out).
- **The sign-in provider is trusted for `sub`, `email` and `email_verified`.** The allowlist and admin rights go by
  email.
- **Admins see everything.** People in `ADMIN_EMAILS` can read every conversation, trace and run, including data they
  couldn't query themselves. They can also edit the prompts that everyone's agents follow, start any workflow
  and delete workflow runs.
- **The gateway decides on data access.** The tool prefix per agent is there to keep agents on topic, not to protect data.
- **Model output is not trusted to decide access.** The model chooses which allowed tools to call and with what
  arguments, and text in the data can influence it. The credential sets the limit on what it can reach.

## Known gaps

1. **Traces keep full contents, with no retention job.** Questions, prompts, tool arguments and query results stay in
   SQLite until someone deletes the conversation. The parameters and step results of workflow runs stay until an
   admin deletes the run, and so do the messages, replies, tool arguments and tool results of every call its steps
   made. The platform doesn't encrypt the file.
2. **Shared service keys are still the default.** Until `person-assertion` is on, everyone on the allowlist gets the same
   data, and the gateway's log can't tell people apart.
3. **The hosted apps data agent uses its own identity.** The gateway sees neither the person nor this platform, in either
   mode. Leave `NEXOS_APPS_AGENT_ID` empty to turn the agent off.
4. **Leaving takes up to 12 hours** for someone removed only at the provider. Also take them off the allowlist.
5. **Sessions can't be revoked one by one.** Taking the person off the allowlist or changing `SESSION_SECRET` are the
   two ways.
6. **API keys don't expire,** and there is no rate limit in the platform for them or for people.
7. **Conversations and runs go by email.** A reused email address gives its new owner the old conversations and runs.
8. **The container runs as root,** so that it can write to `/data` (see the `Dockerfile`).
9. **Answers can be older than rights.** What an agent once returned stays readable to the conversation's owner after
   they lose access at the gateway.
10. **An agent's file isn't all it is told.** Admins can replace its prompt and routing description without a review. The
    inventory shows that a saved version is in effect, and `/admin/prompts` who saved it.
11. **Owner teams aren't filled in yet,** and the data classes were written from the agents' descriptions. Their owners
    should confirm both.
12. **Any admin can start any workflow.** Everyone else is limited per workflow: a program can start, and have resumed,
    just the workflows that name its API key in `allowed_api_keys`, and a person who is no admin just those that name
    their email in `allowed_people`. Both are empty by default.
13. **Whoever started a run reads it for as long as they can come in.** `GET /api/runs/<id>` answers the API key or the
    person that started a run, with the parameters and every step's result, also after the workflow stopped naming
    them, and also when the run ran as a service identity with rights that they don't have themselves. With
    `?trace=true` a person also gets what the steps sent to models and tools and what came back, the use case's prompts
    included. A program is refused that (`403`). Run ids are random and a key can't list runs, so it needs the id it was
    given at the start.
14. **A workflow run that runs as a person can't call gateway tools.** Only a service identity and a program have a
    gateway credential in a workflow.
15. **A service identity's key is not protected from other use cases.** A key for each workflow limits what the workflow
    can do at the gateway and names it in the gateway's log. Every use case's code runs in the server's process, which
    holds all of the keys, so one use case could read another's. Review is what prevents it.
16. **Starting a workflow with a service identity lends its rights.** Whoever may start it gets work done, and reads
    results, with the service identity's rights at the gateway, not their own. Name in `allowed_people` and
    `allowed_api_keys` only those who may see what the workflow returns.
17. **What the gateway grants each service identity has not been checked.** It is the gateway's owners' to set up.
18. **Nobody is told when a scheduled run fails.** A run that a schedule started is recorded like any other, and only
    admins can read it: `GET /api/runs?trigger=schedule&status=failed`. There is no alert.
19. **Two instances would run every scheduled job twice.** Nothing locks a slot between instances: each has its own
    database. The deployment is one pod, and a second instance needs `SCHEDULER=off`.
20. **Any admin can switch a schedule off or on,** without a review: `POST /api/workflows/<name>/schedule`, from the
    platform's own pages. Every change is stored with who made it and when, and switching on can start one late run at
    once. When a schedule is due and with which parameters is code, and changes only with a pull request and a deploy.

## Checked only against stand-ins

The tests run against stand-ins written for them. They show what the platform sends and how it reacts, not that the real
systems accept it.

| Not yet checked | What to confirm |
|---|---|
| The real sign-in provider | its claims, its keys, and that it accepts the client secret with HTTP Basic |
| The real gateway with service keys | the handshake, the tool names and prefixes, and what each account can reach |
| The real gateway with the token naming the person | everything under [What the gateway must do](identity.md#what-the-gateway-must-do) |
| The usage log | that `X-Request-Id` reaches it unchanged |
| A gateway tool called from a workflow's step | the handshake for a session per call, how the gateway refuses a tool that the identity isn't offered, and which tools return a structured result |
| The apps data agent | the call has never been tried |
| A model that searches the web, for the partnerships news | that the gateway has one, and that it answers in [the shape asked for](../use_cases/partnerships_news/README.md#the-news-sources) |
| The deployed app | the image can't be built from this repo yet |

## Where to look first

| Question | Code | Tests |
|---|---|---|
| Can a bad ID token get in? | `identity/oidc.py`: `finish`, `_checked`, `_person` | `test_sign_in.py` |
| Can a session be forged or outlive the allowlist? | `identity/auth.py`: `_kept`, `current_user` | `test_sign_in.py` |
| Can another site make a change with someone's cookie? | `identity/auth.py`: `own_pages_only` | `test_sign_in.py` |
| Can someone reach another person's conversation? | `entrypoints/conversations.py`: `_visible`; `entrypoints/chat.py`: `chat`, `_run_of` | `test_sign_in.py`, `test_chat.py` |
| Can someone read another person's or program's run, or start a workflow without the right to? | `entrypoints/run_api.py`: `read_run`, `_reader`, `_starter`; `run/workflows.py`: `open_to` | `test_runs.py`, `test_workflow_identity.py`, `test_partnerships_news.py` |
| What does a workflow's run run as, and can it become something else? | `run/workflows.py`: `Workflow.runs_as`, `record`, `resume_unfinished`, `_no_longer_runs_as` | `test_workflow_identity.py` |
| Can a workflow run with another's key, an agent's, or none? | `run/workflows.py`: `register`; `identity/credentials.py`: `ServiceIdentity`, `_gateway_key` | `test_workflow_identity.py` |
| Who can switch a schedule, and can anything but the scheduler start a run as one? | `entrypoints/admin.py`: `switch_schedule`; `run/workflows.py`: `open_to`; `run/scheduler.py` | `test_schedules.py` |
| Who can delete a run? | `entrypoints/run_api.py`: `delete_run` | `test_runs.py` |
| Does a run go on after its starter lost access? | `entrypoints/run_api.py`: `may_still_run`; `run/workflows.py`: `open_to` | `test_runs.py`, `test_workflow_identity.py` |
| Which credential goes to the gateway? | `gateways/mcp.py`: `_gateway`, `call_tool`; `identity/credentials.py`: `_gateway_key` | `test_chat.py`, `test_delegation.py`, `test_step_calls.py`, `test_workflow_identity.py` |
| What does the token naming the person say? | `identity/delegation.py`: `_mint` | `test_delegation.py` |
| Can a bad or unreviewed agent be loaded? | `run/manifests.py`: `_load`, `_read` | `test_manifests.py` |
| Who sees the lists of agents and workflows, and do they hide secrets? | `entrypoints/admin.py`: `_inventory_reader`; `run/inventory.py` | `test_manifests.py`, `test_workflow_identity.py` |
| Are the stored runs kept when the table gets its new columns? | `core/db.py`: `_add_started_by` | `test_workflow_identity.py` |
| Can a credential leak into a trace? | `gateways/mcp.py`: `_say_status` | `test_chat.py`, `test_delegation.py`, `test_step_calls.py` |
| Can a workflow's step use another identity's gateway key? | `run/workflows.py`: `StepContext.call_tool`; `identity/credentials.py`: `_gateway_key` | `test_step_calls.py`, `test_workflow_identity.py` |

The code is in [`apps/agent-chat/src/agent_chat`](../apps/agent-chat/src/agent_chat), one folder per
[layer](architecture.md#layers), and the tests in [`apps/agent-chat/tests`](../apps/agent-chat/tests).
