import hashlib
from base64 import urlsafe_b64encode
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import standins

# As scripts/hash-password.mjs of the TypeScript server made them: entries in use must keep working.
HASH = ".".join(
    ["scrypt"]
    + [
        urlsafe_b64encode(part).decode().rstrip("=")
        for part in (b"salt", hashlib.scrypt(b"a-password", salt=b"salt", n=16384, r=8, p=1, dklen=32))
    ]
)


@pytest.fixture(scope="session")
def ui(tmp_path_factory: pytest.TempPathFactory) -> Path:
    ui = tmp_path_factory.mktemp("ui")
    (ui / "assets").mkdir()
    (ui / "index.html").write_text("the page")
    (ui / "assets/index-1a2b.js").write_text("// the page")
    return ui


@pytest.fixture(scope="session")
def addresses(ui: Path) -> tuple[str, str]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("UI_DIR", str(ui))
        from agent_chat import chat, main, runs
    runs.KEEP_ALIVE_S = 0.2
    chat.AGENT_WAIT_S = 1.0
    return standins.serve(main.app), standins.serve(standins.app)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, addresses: tuple[str, str]) -> standins.World:
    _, outside = addresses
    for name, value in {
        "DATA_DIR": str(tmp_path),
        "SESSION_SECRET": "a-secret",
        "APP_USERS": ",".join(f"{name}@example.com:{HASH}" for name in ("ana", "bo", "root")),
        "ADMIN_EMAILS": "Root@example.com",
        "API_KEYS": "evals:key-1",
        "APP_URL": "https://platform.test",
        "NEXOS_API_URL": f"{outside}/v1",
        "NEXOS_API_KEY": "model-key",
        "NEXOS_MODEL_ID": "a-model",
        "MCP_GATEWAY_URL": f"{outside}/mcp",
        "MCP_KEY_FINANCE": "mcpk_finance",
        "MCP_KEY_NORDSEC_BASE": "mcpk_base",
        "NEXOS_APPS_AGENT_ID": "",
        "NEXOS_AGENT_API_KEY": "",
        "BUSINESS_CONTEXT_URL": f"{outside}/service",
        "BUSINESS_CONTEXT_TOKEN": "platform-token",
    }.items():
        monkeypatch.setenv(name, value)
    standins.world.__init__()
    return standins.world


@pytest.fixture
def visitor(world: standins.World, addresses: tuple[str, str]) -> Iterator[httpx.Client]:
    """Someone on the app's own pages, not signed in."""
    with httpx.Client(base_url=addresses[0], headers={"sec-fetch-site": "same-origin"}, timeout=20) as client:
        yield client


def sign_in(client: httpx.Client, email: str = "ana@example.com") -> httpx.Client:
    answer = client.post("/api/login", json={"email": email, "password": "a-password"})
    assert answer.status_code == 200, answer.text
    return client


@pytest.fixture
def ana(visitor: httpx.Client) -> httpx.Client:
    return sign_in(visitor)
