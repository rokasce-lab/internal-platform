"""The layers import only what their docstrings say they may, and a use case only what the platform offers it."""

import ast
from pathlib import Path

import agent_chat
from agent_chat import connectors, gateways, run

PACKAGE = Path(agent_chat.__file__).parent
HERE = Path(__file__).resolve().parent
USE_CASES = [HERE / "fixtures/use_cases", HERE.parents[1].parent / "use_cases"]  # the tests' own, and the repo's

# What each layer may import of the others. main.py, which puts the app together, may import them all.
MAY_IMPORT = {
    "core": set(),
    "identity": {"core"},
    "connectors": {"core", "identity"},
    "gateways": {"core", "identity"},
    "context": {"core", "identity"},
    "run": {"core", "identity", "connectors", "gateways", "context"},
    "entrypoints": {"core", "identity", "connectors", "gateways", "context", "run"},
}


class Imports(ast.NodeVisitor):
    """The full names of what a module imports when it runs. An import for type checking alone doesn't count."""

    def __init__(self, package: str) -> None:
        self.package, self.found = package.split("."), set[str]()

    def visit_If(self, node: ast.If) -> None:
        for_types = isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
        for child in node.orelse if for_types else ast.iter_child_nodes(node):
            self.visit(child)

    def visit_Import(self, node: ast.Import) -> None:
        self.found |= {alias.name for alias in node.names}

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        above = self.package[: len(self.package) - node.level + 1] if node.level else []
        module = ".".join([*above, *filter(None, [node.module])])
        self.found |= {module} | {f"{module}.{alias.name}" for alias in node.names}


def imports(source: str, package: str) -> set[str]:
    found = Imports(package)
    found.visit(ast.parse(source))
    return found.found


def of_the_platform(names: set[str]) -> set[str]:
    return {name for name in names if name.split(".")[0] == "agent_chat"}


def test_what_counts_as_an_import() -> None:
    source = """
from typing import TYPE_CHECKING
from ..entrypoints import chat
from . import mcp
from .model import Tool
import agent_chat.run.loop
if TYPE_CHECKING:
    from ..run.manifests import DomainAgent
else:
    from ..context import business_context
def late():
    from agent_chat import main
"""
    assert of_the_platform(imports(source, "agent_chat.gateways")) == {
        "agent_chat.entrypoints",
        "agent_chat.entrypoints.chat",
        "agent_chat.gateways",
        "agent_chat.gateways.mcp",
        "agent_chat.gateways.model",
        "agent_chat.gateways.model.Tool",
        "agent_chat.run.loop",
        "agent_chat.context",
        "agent_chat.context.business_context",
        "agent_chat",
        "agent_chat.main",
    }


def test_the_layers_import_only_what_they_may() -> None:
    folders = {entry.name for entry in PACKAGE.iterdir() if entry.is_dir() and entry.name != "__pycache__"}
    assert folders == set(MAY_IMPORT)
    assert {file.name for file in PACKAGE.glob("*.py")} == {"__init__.py", "main.py"}  # everything else is in a layer
    wrong = []
    for layer, allowed in MAY_IMPORT.items():
        assert ast.get_docstring(ast.parse((PACKAGE / layer / "__init__.py").read_text())), layer
        for file in sorted((PACKAGE / layer).rglob("*.py")):
            package = ".".join(file.parent.relative_to(PACKAGE.parent).parts)
            for name in sorted(of_the_platform(imports(file.read_text(), package))):
                if (name.split(".") + [""])[1] not in {layer, *allowed}:
                    wrong.append(f"{file.relative_to(PACKAGE)} imports {name}")
    assert wrong == []


def test_use_cases_import_only_what_the_platform_offers() -> None:
    offered = {"agent_chat.run": run, "agent_chat.gateways": gateways, "agent_chat.connectors": connectors}
    allowed = set(offered) | {f"{package}.{name}" for package, module in offered.items() for name in module.__all__}
    assert "agent_chat.run.Workflow" in allowed and "agent_chat.run.workflows" not in allowed
    read, wrong = 0, []
    for folder in USE_CASES:
        for file in sorted(folder.rglob("*.py")):  # nothing, where the folder isn't there
            read += 1
            package = ".".join(file.parent.relative_to(folder.parent).parts)
            for name in sorted(of_the_platform(imports(file.read_text(), package)) - allowed):
                wrong.append(f"{file} imports {name}")
    assert read and wrong == []
