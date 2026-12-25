# Identity

Who the platform thinks is asking, what it lets them do, and who the MCP gateway sees. Written for the people who run
the platform and for those who review it.

There are two kinds of asker:

- **A person**, signed in at the OpenID Connect provider, using the pages.
- **A program**, known by the name of its API key, using the tool API or starting workflows.

Nobody asks as the third kind of identity. It is only what a workflow's runs run as:

- **A service identity**, one for each workflow that declares one: that workflow's own account at the MCP gateway. See
  [runs](#runs).

A run can also start with nobody asking: a workflow's **schedule** starts it. A schedule is no identity and has no
rights. The run it starts runs as the workflow's service identity.

## Who the gateway sees

| Asker | Mode | What the gateway gets | Who the gateway sees |
|---|---|---|---|
| Person, web chat | `service-key` (default) | the agent's key, `MCP_KEY_*` | the agent's service account, the same for everyone |
| Person, web chat | `person-assertion` | a short-lived token signed by the platform | the person, with the agent named as acting for them |
| Program, tool API or [a workflow's step](#in-a-workflows-step) | either | the program's key, from `API_GATEWAY_KEYS` | the program's service account |
| Program without a key in `API_GATEWAY_KEYS` | either | nothing: no call is made | nobody |
| Person, [a workflow's step](#in-a-workflows-step) | either | nothing: no call is made | nobody |
| Person, through the apps data agent | either | whatever nexos.ai sends; the platform isn't involved | the hosted agent's own nexos.ai identity |
| Workflow run with a service identity | either | the service identity's key, from the variable its workflow names | the workflow's service account, whoever started the run |

The mode is `MCP_GATEWAY_CREDENTIAL`. The platform's own trace of a chat turn records who asked, and a workflow
run's record who started it.

## Signing in

Sign-in is OpenID Connect's authorization code flow, with PKCE, `state` and `nonce`. The provider is only
configuration. The code is in [`oidc.py`](../apps/agent-chat/src/agent_chat/identity/oidc.py) and
[`auth.py`](../apps/agent-chat/src/agent_chat/identity/auth.py).

```mermaid
sequenceDiagram
  actor B as Browser
  participant S as Platform
  participant I as Provider
  B->>S: GET /api/login
  S->>I: read the discovery document
  S-->>B: redirect, and a sign-in cookie for 10 minutes
  B->>I: sign in
  I-->>B: redirect back with a code and state
  B->>S: GET /api/login/callback
  S->>S: state matches this browser's cookie?
  S->>I: discovery document, then code, PKCE verifier and client secret
  I-->>S: ID token and access token
  S->>I: read the signing keys
  S->>S: check the ID token
  opt email or email_verified is missing from the ID token
    S->>I: UserInfo, with the access token
    I-->>S: sub, email, email_verified
    S->>S: same sub as the ID token?
  end
  S->>S: email verified and allowed?
  alt all checks pass
    S-->>B: session cookie for 12 hours
  else any check fails
    S-->>B: back to /login with a general reason
  end
```

What is checked in the ID token:

| Claim | Check |
|---|---|
| signature | by the key the token names, from the provider's published keys. Only RSA, EC and EdDSA algorithms: never `none` or a shared secret |
| `iss` | exactly `OIDC_ISSUER` |
| `aud` | includes `OIDC_CLIENT_ID` |
| `azp` | if present, is `OIDC_CLIENT_ID` |
| `exp`, `iat` | present and valid, allowing 60 seconds of clock difference |
| `nonce` | the one this browser was sent with |
| `sub` | present |
| `email`, `email_verified` | an email, and exactly `true` |

**UserInfo.** Some providers leave the email out of the ID token (Okta can, for example). If `email` or `email_verified`
is missing, the platform asks the UserInfo endpoint and uses its answer for both, whatever the ID token said about the
other one. So an ID token with an email and `email_verified: false` is refused without asking, but one without an email
and with `email_verified: false` is decided by UserInfo's answer.

The sign-in page shows only a general reason. The log has the exact one.

## Who may sign in, and who may ask

```mermaid
flowchart TD
  start["Request to ask a question"] --> kind{"Web chat or tool API?"}
  kind -->|web chat| page{"Sent from the platform's own page?"}
  page -->|no| r403["403"]
  page -->|yes| cookie{"Valid session cookie, under 12 hours old?"}
  cookie -->|no| r401["401: sign in"]
  cookie -->|yes| allowed{"Email on OIDC_ALLOWED_EMAILS, or in OIDC_ALLOWED_DOMAIN?"}
  allowed -->|"no, or neither is set"| r401
  allowed -->|yes| owner{"New conversation, or their own?"}
  owner -->|"no, an admin"| r403
  owner -->|"no, anyone else"| r404["404"]
  owner -->|yes| ask["The turn runs"]
  kind -->|tool API| key{"Key listed in API_KEYS?"}
  key -->|no| k401["401"]
  key -->|yes| own{"New conversation, or this key's own?"}
  own -->|no| r404
  own -->|yes| ask
```

**The allowlist.** Someone may sign in if their email is on `OIDC_ALLOWED_EMAILS`, or its domain is exactly
`OIDC_ALLOWED_DOMAIN` (subdomains don't count). If neither is set, nobody can sign in. In the default gateway mode,
everyone on the allowlist can see everything the agents' service accounts can read, so allow only people who may.

**Sessions.** A session is a signed cookie with the person's email and `sub`. The server keeps no list of sessions.

| Change | When it takes effect |
|---|---|
| Taken off the allowlist | at their next request, once the running server has the new setting |
| Removed or disabled only at the provider | when their session ends, up to 12 hours later |
| Signing out | that browser forgets its cookie. A copy of the cookie would still work until it expires |
| `SESSION_SECRET` changed | everyone is signed out, once the server has the new value |

Settings are environment variables. A running process doesn't see a change made outside it, so in practice "has the new
setting" means after a restart. A turn that is already running isn't stopped by any of these.

## Conversations

A conversation belongs to whoever started it: a person's email, or `api:<name>` for a program.

| | The owner | An admin (`ADMIN_EMAILS`) | Anyone else |
|---|---|---|---|
| Read the messages and trace | yes | yes | no (`404`) |
| Stop a turn, delete the conversation | yes | yes | no |
| Ask in it | yes | no (`403`) | no |

Only the owner may ask, because the answers come with the rights of whoever asks. An admin who wants to follow up starts
their own conversation.

Conversations are tied to the email, not to the provider's `sub`. Someone whose email changes loses sight of their old
conversations, and someone given a former colleague's address would see that colleague's.

## Runs

Every chat turn and workflow run is recorded with two things: who or what **started** it, and what it **runs as**,
which is whose rights it has. A person is recorded with email and `sub`, a program with its key's name, a service
identity with its name, and a schedule with the name of the workflow that declares it.

| Run | Started by | Runs as |
|---|---|---|
| Chat turn on the page | the person who asked | the same person |
| Tool API turn | the program | the same program |
| Workflow without a service identity | the person or program that started it | the same |
| Workflow with a service identity | the person or program that started it | the service identity, whoever started it |
| Workflow started by its schedule | the schedule | the service identity, which a workflow with a schedule must have |

Who started a run decides who may read it:

| | The person who started it | An admin | A program | Anyone else |
|---|---|---|---|---|
| Read a run | yes | yes | only one that its key started, else `404`. It can't list runs (`401`) | no (`404`) |
| Start a workflow | an admin: any. Anyone else: only one that names their email, else `404` | yes | only one that names its key, else `404` | no (`404`) |
| Delete a workflow run that is over | only if an admin | yes | no (`403`) | no (`404`) |

**Who may start a workflow.** An admin may start any. A workflow names everyone else who may: people by email in
`allowed_people`, programs by their key's name in `allowed_api_keys`. Both are empty unless the workflow says
otherwise. A person starts one from the platform's own pages, like any other change.

**Scheduled runs.** A run that a workflow's [schedule](architecture.md#schedules) started was started by nobody, so
only admins can read it. A program can't, also not one whose API key has the workflow's name: the record says that a
schedule started the run, not an API key. Nothing that comes in over HTTP can start a run as a schedule: only the
server's own scheduler does, and only for the workflow that declares the schedule.

**Service identities.** A workflow can declare a service identity where it is registered: a name, and the name of the
environment variable that has its gateway key. Every run of that workflow then runs as the service identity, whoever
started it, and its steps are told so (`context.runs_as`). The run still records who started it.

There is one per workflow, so that the gateway can grant each workflow only its own tools, and so that the gateway's
log names the workflow. A job that nobody starts by hand then doesn't run with one person's rights, and doesn't stop
when that person leaves. A workflow without a service identity runs as whoever started it. That is why a workflow
with a schedule must declare one: the server doesn't start otherwise.

The server doesn't start when a workflow's service identity can't be used:

- its variable is not set
- another workflow declares the same variable, or a service identity of the same name
- its variable is an agent's `gateway.key_env`

The error names the workflow and the service identity, and the variable where that is the cause, never a key. A key for each workflow limits what
that workflow can do at the gateway, and makes its calls traceable. It doesn't protect one use case's key from another
use case's code: all of them run in the server's process, which holds every key. Review does that.

**After a restart.** A workflow run that a restart interrupted goes on as what its record says it runs as, never as
something else. It is resumed only if:

- whoever started it could still start it. So taking an API key out of `API_KEYS` and restarting also ends the workflow
  runs that the program started. So does taking its name off the workflow's `allowed_api_keys`, or a person's email off
  `allowed_people`, for the runs of that workflow
- for a run that runs as a service identity: the workflow still declares that service identity, and its variable is
  set
- for a run that a schedule started: the workflow still declares a schedule. Whether the scheduler is switched on
  doesn't matter

Otherwise the run fails, and its error says which of these it was. Like conversations, runs go by email.

## Gateway credentials

Each agent run opens its own connection to the gateway with one kind of credential, chosen by who is asking. The agent
span's `gatewayCredential` in the trace says which: `person-assertion`, or `service-key` for an agent's or a program's
key.

What the gateway answers is handled like this, whichever credential was sent:

| The gateway | What the orchestrator is told |
|---|---|
| offers none of the agent's tools | whoever asked has no access to this agent. The agent isn't run |
| answers `401` | the platform's credential was not accepted: a fault of the platform, not of anyone's rights |
| answers `403` to a token naming a person | the person who asked has no access through this agent |
| answers `403` to a service account key, or any `5xx` | the gateway's error, with its status |

In each case only that agent fails; the orchestrator can still use the others. No other credential is tried.

### Fixed key per agent (default)

```mermaid
sequenceDiagram
  participant A as Agent run, for a person
  participant G as MCP gateway
  A->>G: open a session and list tools, with the agent's MCP_KEY
  G-->>A: the tools of the agent's service account
  A->>G: tool call, same key
  G-->>A: result
  Note over G: Sees the service account, not the person
```

The gateway can't tell people apart. Its log shows the agent's service account, and only the platform's trace says who
asked. The server doesn't start while an agent's key is missing.

### Token naming the person

With `MCP_GATEWAY_CREDENTIAL=person-assertion`, the platform signs a short token (a JWT) that names the person, and
sends it instead of the agent's key. The gateway can then apply that person's own rights. It is off by default, until
the gateway supports it. The format is all in
[`delegation.py`](../apps/agent-chat/src/agent_chat/identity/delegation.py).

```mermaid
sequenceDiagram
  participant A as Agent run, for a person
  participant P as Signer, in the platform
  participant G as MCP gateway
  A->>P: name this person, agent and turn
  P-->>A: token 1, valid for 5 minutes
  A->>G: open a session and list tools, with token 1
  G-->>A: the tools this person may use
  A->>G: tool calls, with token 1
  G-->>A: results
  Note over A,P: Under a minute left on token 1
  A->>P: a new one for the next request
  P-->>A: token 2, valid for 5 minutes
  A->>G: tool call in the same session, with token 2
  alt accepted
    G-->>A: result
  else 401 or 403
    G-->>A: refusal
    Note over A: The agent run fails, never falling back to the MCP_KEY
  end
```

| Claim | Value |
|---|---|
| `iss` | the platform's client id at the gateway (`MCP_ASSERTION_ISSUER`) |
| `sub` | the sign-in provider's id for the person |
| `email` | the person's verified email |
| `aud` | the gateway (`MCP_ASSERTION_AUDIENCE`) |
| `iat`, `exp` | when it was made, and 5 minutes later |
| `jti` | a unique id for this token. One token is used for many requests |
| `act` | who acts for the person: `client_id` is the platform, `sub` is the agent's id, such as `finance` |
| `run_id` | the id of the turn in the platform's trace |

The header has `kid`, the id of the signing key. The algorithm is ES256.

- **One token, one agent run.** It isn't shared between people, turns or agents, and neither is the gateway session or
  its tool list.
- **No fallback.** A refusal fails that agent, and the orchestrator is told why. The agent's service key is never used
  instead.
- **Wrong settings fail closed.** With a missing or unusable signing setting, the agent fails before calling the gateway.
- **The email and `sub` come from sign-in**, so they can be up to 12 hours old.

### Key per program

```mermaid
sequenceDiagram
  participant C as Program
  participant S as Platform
  participant G as MCP gateway
  C->>S: POST /api/agent with its API key
  S->>S: find the key's name in API_KEYS
  S->>S: find that name in API_GATEWAY_KEYS
  alt there is a gateway key
    S->>G: every agent uses the program's gateway key
    G-->>S: the tools and data of its service account
    S-->>C: answer
  else there is none
    S-->>C: status error, no data access configured
  end
```

The missing gateway key is noticed when the orchestrator first calls a domain agent. A question that needs no agent is
still answered.

### In a workflow's step

A step calls a gateway tool with `context.call_tool`, with no agent in between. The gateway is shown the credential of
what the run runs as, in both modes of `MCP_GATEWAY_CREDENTIAL`
([`credentials.py`](../apps/agent-chat/src/agent_chat/identity/credentials.py), `_gateway_key`):

| The run runs as | The gateway is shown | Without it |
|---|---|---|
| a service identity | its own key, from the variable its workflow names | the step fails at once: "no gateway key configured", with the variable's name |
| a program, by its API key | that program's gateway key, under the key's name in `API_GATEWAY_KEYS`: the same service account as its tool API turns | the step fails at once: "no data access configured" |
| a person | nothing: a person has no gateway key of their own, and the token that names a person is made for an agent's run | the step fails at once, and says that the workflow needs a service identity |

- **No fallback.** An agent's key is never used for a step, nor another program's or workflow's. Nothing is sent to the
  gateway for a run without a credential.
- **The key goes to the gateway only:** not to the run's record, a log or an error message.
- **Each call opens its own connection**, whose requests all carry the id of the call's span: see
  [joining a trace](operations.md#joining-a-trace-to-the-gateways-usage-log). The span's `gatewayCredential` is
  `service-key`.
- **A `401`** fails the call with "the platform's credential for the run's identity was not accepted", and a `5xx` with
  the gateway's error and status: the step may be tried again. A `403` ends the step at once (`GiveUp`): "the run's
  identity is not granted the tool", with the gateway's error and status. The credential is left out of every error.
- **What the identity may use is the gateway's to decide.** Before each call the platform lists the tools the gateway
  offers that identity; a tool not among them ends the step at once, with the same message, and is never called.

So a workflow without a service identity can call gateway tools only when a program starts it. A person who starts one
by hand gets the error at the first tool call.

## What the tool API can and can't do

| It can | It can't |
|---|---|
| ask questions, as its own service account | act for a person: there is no field for one |
| continue its own conversations | read or continue anyone else's |
| poll its own questions | stop a run, list or delete conversations |
| start a workflow that names its key. The run runs as the program, or as the workflow's service identity | list runs, or read anyone else's |
| read a run that it started, with its steps' results | delete the record of a run, its own included |
| | use the apps data agent, which can't carry the program's identity |
| | read traces, edit prompts or reach business context |

An API key is a fixed secret with no expiry. To revoke it, take it out of `API_KEYS` and restart.

## What the gateway must do

For the default mode and for programs: accept a service account key as a bearer credential, and limit what each account
can reach.

For a workflow's service identity: the same, with one account for each workflow, granted only that workflow's tools.
The gateway's owners issue the account and its key; the platform only reads the key from the variable that the workflow
names.

For `person-assertion`, the gateway must also:

1. Accept the token as the bearer credential on every request, including opening and closing a session.
2. Verify the signature with the platform's public key, found by `kid`, and accept only the agreed algorithm.
3. Check `iss`, `aud` and `exp`, and refuse tokens that live longer than 5 minutes.
4. Find the person by `sub` or `email`, and apply **their** rights to both the tool list and every tool call.
5. When the person has no access, answer `403` or offer no tools. Answer `401` only when it doesn't accept the token
   itself.
6. Bind a session to the person who opened it, and let it continue when a newer token for the same person arrives.
7. Log the person, the agent from `act`, and `X-Request-Id`.

This list is what the platform's code needs or assumes. None of it is agreed yet. **To settle with the gateway's
owners:**

- the claim names, and the shape of `act`
- whether people are matched by `sub` or `email`. `sub` only helps if the gateway knows the same provider's ids
- that one `jti` comes with many requests, so it can't be used to allow a token only once
- that a session may outlive the token it was opened with
- how the gateway gets the public key. The platform doesn't publish it at an address
- how much clock difference to allow
- whether the platform may name any person, or only some

## Business context

For the business context page, the platform tells business-context-service who is asking: the person's email in
`X-User-Email`, along with a shared secret (`BUSINESS_CONTEXT_TOKEN`). The service trusts the email because of the
secret, and its own `ADMINS` setting decides who may use the page. The browser's cookies are not passed on.
