"""The business context: what the products' teams wrote down for people and agents to read, and the exact values a
workflow runs with. Two modules: the pass-through from the business-context page to business-context-service, route
included (business_context.py), and the reader of a workflow's settings, which checks them and gives them a version
(workflow_settings.py). It may import `core` and `identity`; it must not import `entrypoints`, `run`, `gateways` or
`connectors`.
"""
