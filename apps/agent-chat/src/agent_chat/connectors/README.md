# connectors

Clients for systems that the platform reaches **directly**, with its own credential for that system, instead of through
the MCP gateway or the model gateway. There are none yet.

A connector belongs here when all of these hold:

- the system is not behind a gateway: a tool that the MCP gateway offers is used through
  [`gateways/mcp.py`](../gateways/mcp.py), and a model or a hosted agent through
  [`gateways/model.py`](../gateways/model.py)
- more than one use case needs it, or the platform itself does. A client that only one use case needs lives in that use
  case's folder under [`use_cases/`](../../../../../use_cases)
- it is a client and nothing else: it sends requests and returns what came back. What to do with the answer is the
  caller's business

One module per system, named after it (`crm.py`, `mailer.py`). It reads its address and credential from the settings
([`core/settings.py`](../core/settings.py)), never from an argument, and names its environment variables in
[`.env.example`](../../../.env.example) and [`docs/configuration.md`](../../../../../docs/configuration.md).

A connector may import `core` and `identity`, and no other layer. What a use case may import from here is named in
`__all__` in [`__init__.py`](__init__.py).
