"""The clients of the two gateways that the agents' work goes out through: the MCP gateway for data tools, and the model
gateway (nexos.ai) for model calls and the agents hosted there. It may import `core` and `identity`; it must not import
`entrypoints`, `run`, `context` or `connectors`. Where a signature names one of `run`'s agent definitions, the import is
for type checking alone.

What is named here is all that a use case imports from this package: one plain model call for a workflow's step. The
other clients serve the orchestrator's agents only.
"""

from .model import Completion, complete

__all__ = ["Completion", "complete"]
