"""Importing a layer loads only the layers that docs/architecture.md, "Layers", says it may import."""

import subprocess
import sys

import pytest

# The table in docs/architecture.md. main.py, which puts the app together, is not a layer: no layer may load it.
MAY_IMPORT = {
    "core": set(),
    "identity": {"core"},
    "connectors": {"core", "identity"},
    "gateways": {"core", "identity"},
    "context": {"core", "identity"},
    "run": {"core", "identity", "connectors", "gateways", "context"},
    "entrypoints": {"core", "identity", "connectors", "gateways", "context", "run"},
}

LOAD_LAYER = """
import importlib, pkgutil, sys
layer = importlib.import_module("agent_chat." + sys.argv[1])
for module in pkgutil.walk_packages(layer.__path__, layer.__name__ + "."):
    importlib.import_module(module.name)
print(*{name.split(".")[1] for name in sys.modules if name.startswith("agent_chat.")})
"""


@pytest.mark.parametrize("layer", MAY_IMPORT)
def test_a_layer_loads_only_the_layers_it_may_import(layer: str) -> None:
    child = subprocess.run([sys.executable, "-c", LOAD_LAYER, layer], check=False, capture_output=True, text=True)
    assert child.returncode == 0, child.stderr
    loaded = set(child.stdout.split())
    assert layer in loaded
    assert loaded - {layer} <= MAY_IMPORT[layer]
