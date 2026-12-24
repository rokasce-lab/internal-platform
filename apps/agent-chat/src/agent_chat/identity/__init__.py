"""Who is asking, and as whom the platform acts for them: sign-in at the OpenID Connect provider, sessions, who may sign
in and who is an admin, programs' API keys, the signed assertion that names a person to the MCP gateway, who started a
run and what it runs as (a workflow's service identity among them), and which gateway key each of those gets. It may import `core` only: never `entrypoints`, `run`, `context`, `gateways` or
`connectors`. Where a signature names one of `run`'s agent definitions, the import is for type checking alone.
"""
