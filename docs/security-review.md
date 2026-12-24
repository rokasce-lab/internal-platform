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
| Record of runs | only traces of chat turns | every turn and workflow run, with who it ran as | `core/db.py`, `run/workflows.py`, `entrypoints/run_api.py` |

## The list of agents

`GET /api/agents` lists the orchestrator and every agent the running server has loaded: its owner team, purpose, model,
tools (by prefix and backend), data classes, entry points, the credential the gateway gets, and whether an admin's prompt
is used instead of the file's. It has no secrets. Admins can read it, and so can the people in `INVENTORY_READERS`, who
get no other admin right: put reviewers there. The fields, and what the list can't tell, are in
[agents.md](agents.md#the-inventory).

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
   admin deletes the run. The platform doesn't encrypt the file.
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
12. **Any admin can start any workflow.** Only programs are limited per workflow: an API key can start, and have resumed,
    just the workflows that name it in `allowed_api_keys`, which is empty by default.
13. **A program reads its runs for as long as it has its key.** `GET /api/runs/<id>` answers the API key that a run ran
    as, with the parameters and every step's result, also after the workflow stopped naming the key. Run ids are random
    and a key can't list runs, so it needs the id it was given at the start.
14. **A workflow step's model calls have no trace.** Only the run's token counts say that they were made. What the
    step stored as its result is in the run.

## Checked only against stand-ins

The tests run against stand-ins written for them. They show what the platform sends and how it reacts, not that the real
systems accept it.

| Not yet checked | What to confirm |
|---|---|
| The real sign-in provider | its claims, its keys, and that it accepts the client secret with HTTP Basic |
| The real gateway with service keys | the handshake, the tool names and prefixes, and what each account can reach |
| The real gateway with the per-person token | everything under [What the gateway must do](identity.md#what-the-gateway-must-do) |
| The usage log | that `X-Request-Id` reaches it unchanged |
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
| Can someone read another person's or program's run, or start a workflow without the right to? | `entrypoints/run_api.py`: `read_run`, `_reader`, `_starter`; `run/workflows.py`: `open_to` | `test_runs.py`, `test_partnerships_news.py` |
| Who can delete a run? | `entrypoints/run_api.py`: `delete_run` | `test_runs.py` |
| Does a run go on after its owner lost access? | `entrypoints/run_api.py`: `may_still_run`; `run/workflows.py`: `open_to` | `test_runs.py` |
| Which credential goes to the gateway? | `gateways/mcp.py`: `_gateway`; `identity/credentials.py`: `_gateway_key` | `test_chat.py`, `test_delegation.py` |
| What does the per-person token say? | `identity/delegation.py`: `_mint` | `test_delegation.py` |
| Can a bad or unreviewed agent be loaded? | `run/manifests.py`: `_load`, `_read` | `test_manifests.py` |
| Who sees the list of agents, and does it hide secrets? | `entrypoints/admin.py`: `_inventory_reader`; `run/inventory.py` | `test_manifests.py` |
| Can a credential leak into a trace? | `gateways/mcp.py`: `_say_status` | `test_chat.py`, `test_delegation.py` |

The code is in [`apps/agent-chat/src/agent_chat`](../apps/agent-chat/src/agent_chat), one folder per
[layer](architecture.md#layers), and the tests in [`apps/agent-chat/tests`](../apps/agent-chat/tests).
