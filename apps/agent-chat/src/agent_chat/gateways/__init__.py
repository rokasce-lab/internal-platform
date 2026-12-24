"""The clients of the two gateways that all work goes out through: the MCP gateway for tools, and the model gateway
(nexos.ai) for model calls and the agents hosted there. It may import `core` and `identity`; it must not import
`entrypoints`, `run` or `context`. Where a signature names one of `run`'s agent definitions, the import is for type
checking alone.

What is named here is all that a use case imports from this package: one plain model call for a workflow's step, and
the error of a gateway tool that says it failed. A step calls such a tool with StepContext.call_tool, which `run` has.
The other clients serve the orchestrator's agents only.
"""

from .mcp import ToolError
from .model import Completion, complete

__all__ = ["Completion", "ToolError", "complete"]
