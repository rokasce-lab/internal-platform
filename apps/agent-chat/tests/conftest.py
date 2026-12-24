from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import standins
from example_workflow import WORD_COUNT

# The agents' keys, and the key of the service identity of fixtures/use_cases/morning_report.
GATEWAY_KEYS = {
    "MCP_KEY_FINANCE": "mcpk_finance",
    "MCP_KEY_NORDSEC_BASE": "mcpk_base",
    "MORNING_REPORT_GATEWAY_KEY": "mcpk_report",
}
USE_CASES = Path(__file__).resolve().parent / "fixtures/use_cases"


@pytest.fixture(scope="session")
def ui(tmp_path_factory: pytest.TempPathFactory) -> Path:
    ui = tmp_path_factory.mktemp("ui")
    (ui / "assets").mkdir()
    (ui / "index.html").write_text("the page")
    (ui / "assets/index-1a2b.js").write_text("// the page")
    return ui


@pytest.fixture(scope="session")
def addresses(ui: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("UI_DIR", str(ui))
        for name, value in GATEWAY_KEYS.items():  # the server doesn't start without these
            patch.setenv(name, value)
        for name in ("MCP_GATEWAY_CREDENTIAL", "NEXOS_APPS_AGENT_ID"):
            patch.delenv(name, raising=False)
        patch.setenv("DATA_DIR", str(tmp_path_factory.mktemp("start")))  # opened when the server starts
        patch.setenv("USE_CASES_DIR", str(USE_CASES))  # loaded when the server starts
        patch.setenv("SCHEDULER", "off")  # read when the server starts: the tests say what time it is, not its clock
        from agent_chat import main
        from agent_chat.entrypoints import chat
        from agent_chat.run import runs, workflows

        runs.KEEP_ALIVE_S = 0.2
        chat.AGENT_WAIT_S = 1.0
        workflows.register(WORD_COUNT)
        workflows.register(standins.ERRAND)
        return standins.serve(main.app), standins.serve(standins.app)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, addresses: tuple[str, str]) -> standins.World:
    here, outside = addresses
    for name, value in {
        "DATA_DIR": str(tmp_path),
        "SESSION_SECRET": "a-secret",
        "OIDC_ISSUER": f"{outside}/sso",
        "OIDC_CLIENT_ID": standins.CLIENT[0],
        "OIDC_CLIENT_SECRET": standins.CLIENT[1],
        "OIDC_REDIRECT_URL": f"{here}/api/login/callback",
        "OIDC_ALLOWED_EMAILS": "",
        "OIDC_ALLOWED_DOMAIN": "example.com",
        "ADMIN_EMAILS": "Root@example.com",
        "INVENTORY_READERS": "",
        "API_KEYS": "evals:key-1",
        "API_GATEWAY_KEYS": "evals:mcpk_evals",
        "APP_URL": "https://platform.test",
        "NEXOS_API_URL": f"{outside}/v1",
        "NEXOS_API_KEY": "model-key",
        "NEXOS_MODEL_ID": "a-model",
        "MCP_GATEWAY_URL": f"{outside}/mcp",
        **GATEWAY_KEYS,
        "MCP_GATEWAY_CREDENTIAL": "",
        "NEXOS_APPS_AGENT_ID": "",
        "NEXOS_AGENT_API_KEY": "",
        "BUSINESS_CONTEXT_URL": f"{outside}/service",
        "BUSINESS_CONTEXT_TOKEN": "platform-token",
        "SCHEDULER": "",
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
    """As a browser does it: to the provider, back with a code, and on to the chat."""
    standins.world.person = email
    answer = client.get("/api/login", follow_redirects=True)
    assert (answer.status_code, answer.url.path, answer.url.query) == (200, "/", b""), answer.url
    return client


@pytest.fixture
def ana(visitor: httpx.Client) -> httpx.Client:
    return sign_in(visitor)
