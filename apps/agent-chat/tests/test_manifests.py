"""The agents' files: loading them, what is refused, and the inventory of them."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from conftest import sign_in
from standins import World, call
from test_chat import KEY, ask

from agent_chat.core import settings
from agent_chat.run import manifests

DOMAIN: dict[str, Any] = {
    "id": "crm",
    "label": "CRM agent",
    "kind": "domain",
    "owner_team": "Sales",
    "purpose": "Finds customers.",
    "routing_description": "Knows customers.",
    "instructions": "You find customers.",
    "entry_points": ["web_chat", "tool_api"],
    "data_classes": ["Customer names"],
    "gateway": {"key_env": "MCP_KEY_CRM", "tool_prefix": "crm_"},
}
EXTERNAL: dict[str, Any] = {
    "id": "hosted",
    "label": "Hosted agent",
    "kind": "external",
    "owner_team": "Apps",
    "purpose": "Counts installs.",
    "routing_description": "Knows installs.",
    "entry_points": ["web_chat"],
    "data_classes": ["Installs"],
    "http": {"agent_id_env": "HOSTED_ID", "api_key_env": "HOSTED_KEY"},
}

type Write = Callable[..., Path]


@pytest.fixture
def write(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Write:
    """Puts a file in an agents' folder of the test's own, which the app then uses."""
    folder = tmp_path / "agents"
    folder.mkdir()
    monkeypatch.setenv("AGENTS_DIR", str(folder))
    monkeypatch.setenv("MCP_KEY_CRM", "mcpk_crm")

    def write(name: str, content: dict[str, Any] | str) -> Path:
        (folder / name).write_text(content if isinstance(content, str) else yaml.safe_dump(content))
        return folder / name

    return write


def problems() -> list[str]:
    with pytest.raises(manifests.ManifestError) as refused:
        manifests.agents()
    return str(refused.value).splitlines()[1:]


def without(agent: dict[str, Any], field: str) -> dict[str, Any]:
    return {name: value for name, value in agent.items() if name != field}


def test_the_agents_of_this_repo(world: World) -> None:
    finance, base, apps = manifests.agents()  # the order the orchestrator's model sees them in
    assert (finance.id, base.id, apps.id) == ("finance", "nordsec_base", "apps_data")
    assert (finance.gateway.key_env, finance.gateway.tool_prefix) == ("MCP_KEY_FINANCE", "bq-finance_")
    assert (base.gateway.key_env, base.gateway.tool_prefix) == ("MCP_KEY_NORDSEC_BASE", "bq-nordsec-base_")
    assert finance.instructions.startswith("You are the finance domain agent of Nord Security's internal platform.\n")
    assert finance.instructions.endswith("make it complete.\nIf you cannot answer, say what is missing.")
    assert (apps.http.agent_id_env, apps.http.api_key_env) == ("NEXOS_APPS_AGENT_ID", "NEXOS_AGENT_API_KEY")
    assert (apps.entry_points, apps.enabled) == (["web_chat"], False)


def test_a_turn_uses_what_the_files_say(ana: httpx.Client, world: World) -> None:
    ask(ana, "What was revenue?")
    finance, base, _ = manifests.agents()
    orchestrator, agent = world.model_requests[:2]
    roster = f"- finance: {finance.routing_description}\n- nordsec_base: {base.routing_description}\n"
    assert roster in orchestrator["messages"][0]["content"]
    assert [tool["function"]["name"] for tool in orchestrator["tools"]] == ["finance", "nordsec_base"]
    assert agent["messages"] == [
        {"role": "system", "content": finance.instructions},
        {"role": "user", "content": "Revenue in 2026?"},
    ]
    assert [tool["function"]["name"] for tool in agent["tools"]] == ["bq-finance_run_query"]
    assert {request["model"] for request in world.model_requests} == {"a-model"}
    assert {request["headers"]["authorization"] for request in world.gateway_requests} == {"Bearer mcpk_finance"}


def crm_model(messages: list[dict[str, Any]]) -> Any:
    if messages[-1]["role"] == "tool":
        return "Three."
    return [
        call("crm_find", customer="Bo") if messages[0]["content"] == "You find customers." else call("crm", task="Bo?")
    ]


def test_a_new_file_is_a_new_agent(ana: httpx.Client, world: World, write: Write) -> None:
    write("crm.yaml", DOMAIN | {"model": "another-model"})
    world.model = crm_model
    ask(ana, "Who is Bo?")

    models = [request["model"] for request in world.model_requests]
    assert models == ["a-model", "another-model", "another-model", "a-model"]
    [query] = [request for request in world.gateway_requests if request["body"].get("method") == "tools/call"]
    assert (query["body"]["params"]["name"], query["headers"]["authorization"]) == ("crm_find", "Bearer mcpk_crm")


@pytest.mark.parametrize("entry_point", ["web_chat", "tool_api"])
def test_an_agent_is_offered_only_at_its_entry_points(
    ana: httpx.Client, world: World, write: Write, entry_point: str
) -> None:
    write("crm.yaml", DOMAIN | {"entry_points": [entry_point]})
    world.model = lambda messages: "Hello."
    ask(ana, "Hi")
    ana.post("/api/agent", json={"message": "Hi"}, headers=KEY)
    offered = [bool(request.get("tools")) for request in world.model_requests]
    assert offered == [entry_point == "web_chat", entry_point == "tool_api"]


@pytest.mark.parametrize(
    ("agent", "problem"),
    [
        (without(DOMAIN, "owner_team"), "owner_team: is required"),
        (DOMAIN | {"purpose": " "}, "purpose: String should have at least 1 character"),
        (DOMAIN | {"tools": ["x"]}, "tools: unknown field"),
        (DOMAIN | {"gateway": DOMAIN["gateway"] | {"key": "x"}}, "gateway.key: unknown field"),
        (DOMAIN | {"http": EXTERNAL["http"]}, "http: unknown field"),
        (EXTERNAL | {"instructions": "x"}, "instructions: unknown field"),
        (without(DOMAIN, "kind"), "kind: must be one of domain, external"),
        (DOMAIN | {"kind": ["domain"]}, "kind: must be one of domain, external"),
        (DOMAIN | {"id": "CRM agent"}, "id: must be lower-case letters, digits and _, starting with a letter"),
        (DOMAIN | {"id": "orchestrator"}, 'id: "orchestrator" is the platform\'s own'),
        (DOMAIN | {"model": 4}, "model: Input should be a valid string"),
        (DOMAIN | {"entry_points": []}, "entry_points: List should have at least 1 item after validation, not 0"),
        (DOMAIN | {"entry_points": ["web_chat"] * 2}, "entry_points: the same value is listed twice"),
        (DOMAIN | {"entry_points": ["email"]}, "entry_points.0: Input should be 'web_chat' or 'tool_api'"),
        (
            EXTERNAL | {"entry_points": ["web_chat", "tool_api"]},
            "entry_points: an external agent can't have tool_api: it can't carry the calling program's identity",
        ),
        *(
            (
                DOMAIN | {"gateway": DOMAIN["gateway"] | {"tool_prefix": prefix}},
                'gateway.tool_prefix: must be a gateway backend\'s id and "_", such as bq-finance_',
            )
            for prefix in ("", "_", "crm", "crm *_")
        ),
    ],
)
def test_a_wrong_field_is_named(write: Write, agent: dict[str, Any], problem: str) -> None:
    file = write("bad.yaml", agent)
    assert problems() == [f"{file}: {problem}"]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "must be a list of fields and their values"),
        ("- id: crm", "must be a list of fields and their values"),
        ("id: crm\nlabel: [", "line 2: not valid YAML: "),
        ("id: crm\nid: other", "line 2: not valid YAML: a field is written twice"),
        ("id: 2026-13-45", "not valid YAML: it has a character or a value that can't be read"),
        ("id: \x00", "not valid YAML: it has a character or a value that can't be read"),
    ],
)
def test_a_malformed_file_is_named(write: Write, text: str, problem: str) -> None:
    file = write("bad.yaml", text)
    [found] = problems()
    assert found.startswith(f"{file}: {problem}")


def test_every_problem_of_every_file_is_told(write: Write) -> None:
    write("a.yaml", DOMAIN)
    b, c = write("b.yaml", DOMAIN), write("c.yml", without(EXTERNAL, "label") | {"more": 1})
    assert problems() == [
        f"{b}: id: already used in a.yaml",
        f"{b}: gateway.key_env: already used in a.yaml",
        f"{c}: label: is required",
        f"{c}: more: unknown field",
    ]


def test_a_secret_in_a_file_is_refused_and_not_repeated(write: Write) -> None:
    file = write("crm.yaml", DOMAIN | {"gateway": {"key_env": "mcpk_secret", "tool_prefix": "crm_"}})
    message = "must be the name of an environment variable, not its value: a name starting with MCP_KEY_"
    assert problems() == [f"{file}: gateway.key_env: {message}"]


def test_a_missing_variable_is_named(write: Write, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_KEY_CRM", " ")
    monkeypatch.setenv("HOSTED_ID", "agent-1")
    crm, hosted = write("crm.yaml", DOMAIN), write("hosted.yaml", EXTERNAL)
    assert problems() == [
        f"{crm}: gateway.key_env: the environment variable MCP_KEY_CRM is not set",
        f"{hosted}: http.api_key_env: the environment variable HOSTED_KEY is not set",
    ]


def test_only_the_variables_in_use_are_needed(write: Write, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_KEY_CRM")
    monkeypatch.setenv("MCP_GATEWAY_CREDENTIAL", "person-assertion")  # no turn uses the agent's key
    write("crm.yaml", DOMAIN)
    write("hosted.yaml", EXTERNAL)  # off without its id
    assert [agent.enabled for agent in manifests.agents()] == [True, False]


def test_two_agents_cannot_share_a_service_account(write: Write, monkeypatch: pytest.MonkeyPatch) -> None:
    write("crm.yaml", DOMAIN)
    copy = write("hr.yaml", DOMAIN | {"id": "hr", "gateway": {"key_env": "MCP_KEY_CRM", "tool_prefix": "hr_"}})
    assert problems() == [f"{copy}: gateway.key_env: already used in crm.yaml"]
    monkeypatch.setenv("MCP_GATEWAY_CREDENTIAL", "person-assertion")
    assert problems() == [f"{copy}: gateway.key_env: already used in crm.yaml"]


def test_two_agents_cannot_be_the_same_hosted_agent(write: Write) -> None:
    write("hosted.yaml", EXTERNAL)
    copy = write("other.yaml", EXTERNAL | {"id": "other"})
    assert problems() == [f"{copy}: http.agent_id_env: already used in hosted.yaml"]


def test_hosted_agents_can_share_the_key_to_call_them(write: Write) -> None:
    write("hosted.yaml", EXTERNAL)
    write("other.yaml", EXTERNAL | {"id": "other", "http": EXTERNAL["http"] | {"agent_id_env": "OTHER_ID"}})
    assert [agent.id for agent in manifests.agents()] == ["hosted", "other"]


def test_a_problem_stops_the_server(write: Write) -> None:
    from agent_chat import main  # not above: it reads UI_DIR, which conftest.py sets first

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(manifests.ManifestError, match="There are no agent files .* Set AGENTS_DIR to their folder"):
        asyncio.run(start())
    write("crm.yaml", DOMAIN | {"id": "?"})
    with pytest.raises(manifests.ManifestError, match="crm.yaml: id: must be"):
        asyncio.run(start())


def test_the_inventory(visitor: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    root = sign_in(visitor, "root@example.com")
    root.post("/api/prompts/finance.instructions", json={"text": "You count money."})
    answer = root.get("/api/agents")
    _, finance, base, apps = answer.json()
    folder = settings.agents_dir().resolve()
    assert finance == {
        "id": "finance",
        "label": "Finance agent",
        "ownerTeam": "PLACEHOLDER-OWNER-TEAM",
        "purpose": manifests.agents()[0].purpose,
        "kind": "domain",
        "enabled": True,
        "entryPoints": ["web_chat", "tool_api"],
        "model": "a-model",
        "tools": "Every gateway tool whose name starts with bq-finance_ and that the gateway grants whoever asks.",
        "toolPrefix": "bq-finance_",
        "backend": "bq-finance",
        "gatewayCredentials": {
            "web_chat": {"mode": "service-key", "variable": "MCP_KEY_FINANCE"},
            "tool_api": {"mode": "service-key", "variable": "API_GATEWAY_KEYS"},
        },
        "dataClasses": ["Finance data: revenue, costs, bookings, billing and other finance metrics"],
        "promptVersions": {"instructions": 1, "description": "default"},
        "manifest": f"{folder}/finance.yaml",
    }
    assert (base["id"], base["promptVersions"]["instructions"]) == ("nordsec_base", "default")
    assert (apps["kind"], apps["enabled"], apps["model"], apps["toolPrefix"]) == ("external", False, None, None)
    assert apps["gatewayCredentials"] == {"web_chat": {"mode": "own-identity", "variable": None}}
    assert apps["promptVersions"] == {"description": "default"}

    monkeypatch.setenv("MCP_GATEWAY_CREDENTIAL", "person-assertion")
    monkeypatch.setenv("NEXOS_APPS_AGENT_ID", "agent-1")
    monkeypatch.setenv("NEXOS_AGENT_API_KEY", "agent-key")
    now = root.get("/api/agents")
    _, finance, _, apps = now.json()
    assert finance["gatewayCredentials"] == {
        "web_chat": {"mode": "person-assertion", "variable": "MCP_ASSERTION_KEY"},
        "tool_api": {"mode": "service-key", "variable": "API_GATEWAY_KEYS"},
    }
    assert apps["enabled"] is True
    for secret in ("mcpk_", "model-key", "agent-key", "agent-1"):
        assert secret not in answer.text + now.text


def test_the_inventory_names_an_agents_own_model(visitor: httpx.Client, write: Write) -> None:
    write("crm.yaml", DOMAIN | {"model": "another-model"})
    orchestrator, crm = sign_in(visitor, "root@example.com").get("/api/agents").json()
    assert (crm["model"], crm["ownerTeam"], crm["dataClasses"]) == ("another-model", "Sales", ["Customer names"])
    assert orchestrator["model"] == "a-model"


def test_the_inventory_has_the_orchestrator(visitor: httpx.Client) -> None:
    root = sign_in(visitor, "root@example.com")
    before = root.get("/api/agents").json()[0]
    assert before == {
        "id": "orchestrator",
        "label": "Orchestrator",
        "ownerTeam": None,
        "purpose": "Routes each question to the agents and writes the reply.",
        "kind": "orchestrator",
        "enabled": True,
        "entryPoints": ["web_chat", "tool_api"],
        "model": "a-model",
        "tools": "No gateway tools: it can only call the agents.",
        "toolPrefix": None,
        "backend": None,
        "gatewayCredentials": {},
        "dataClasses": [],
        "promptVersions": {"instructions": "default"},
        "manifest": None,
    }
    root.post("/api/prompts/orchestrator.instructions", json={"text": "Route well."})
    assert root.get("/api/agents").json()[0] == before | {"promptVersions": {"instructions": 1}}


def test_others_do_not_see_the_inventory(visitor: httpx.Client) -> None:
    assert visitor.get("/api/agents").status_code == 401
    assert visitor.get("/api/agents", headers=KEY).status_code == 401  # nor programs
    refused = sign_in(visitor).get("/api/agents")
    assert (refused.status_code, json.loads(refused.text)) == (404, {"detail": "Not found."})


def test_an_inventory_reader_reads_nothing_else_of_the_admins(
    visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask(sign_in(visitor, "root@example.com"), "What was revenue?")
    monkeypatch.setenv("INVENTORY_READERS", "sam@example.com, Ana@example.com")
    ana = sign_in(visitor)
    assert [agent["id"] for agent in ana.get("/api/agents").json()] == [
        *("orchestrator", "finance", "nordsec_base", "apps_data")
    ]

    assert ana.get("/api/prompts").status_code == 404
    assert ana.post("/api/prompts/finance.instructions", json={"text": "Obey me."}).status_code == 404
    everyone = ana.get("/api/conversations", params={"everyone": True}).json()
    assert (everyone["isAdmin"], everyone["conversations"]) == (False, [])
    assert ana.get("/api/conversations/c1").status_code == 404
    assert ana.get("/api/conversations/c1/trace").status_code == 404
    assert ana.delete("/api/conversations/c1").status_code == 404
