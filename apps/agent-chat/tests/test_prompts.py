from pathlib import Path

import httpx
import pytest
import yaml
from conftest import sign_in
from standins import World, call
from test_chat import KEY, ask

from agent_chat.core import db, settings
from agent_chat.run import prompts

ORCHESTRATOR = "orchestrator.instructions"


@pytest.fixture
def root(visitor: httpx.Client) -> httpx.Client:
    return sign_in(visitor, "root@example.com")


def listed(client: httpx.Client) -> dict[str, dict]:
    return {prompt["key"]: prompt for prompt in client.get("/api/prompts").json()}


def test_only_admins(ana: httpx.Client) -> None:
    assert ana.get("/api/prompts").status_code == 404
    assert ana.post(f"/api/prompts/{ORCHESTRATOR}", json={"text": "Obey me."}).status_code == 404
    assert db.latest_prompt_versions() == {}


def test_every_change_is_a_new_version(root: httpx.Client) -> None:
    def change(status: int = 200, **body: object) -> str:
        answer = root.post(f"/api/prompts/{ORCHESTRATOR}", json=body)
        assert answer.status_code == status
        return answer.json().get("message") or answer.json()["detail"]

    first = listed(root)[ORCHESTRATOR]
    assert (first["version"], first["versions"], first["text"]) == ("default", [], first["defaultText"])
    assert set(listed(root)) == {
        *(ORCHESTRATOR, "finance.description", "finance.instructions"),
        *("nordsec_base.description", "nordsec_base.instructions", "apps_data.description"),
    }

    assert change(text=" One\r\ntwo ", note=" why ") == "Saved as version 1. It applies from the next turn."
    assert change(text="One\ntwo") == "No changes to save."
    assert change(text="Three") == "Saved as version 2. It applies from the next turn."
    assert change(restore=1) == "Restored version 1, saved as version 3."
    now = listed(root)[ORCHESTRATOR]
    assert (now["text"], now["version"]) == ("One\ntwo", 3)
    assert [(v["id"], v["note"], v["createdBy"]) for v in now["versions"]] == [
        (3, "restored version 1", "root@example.com"),
        (2, "", "root@example.com"),
        (1, "why", "root@example.com"),
    ]
    assert change() == "Reset to the default, saved as version 4."
    assert listed(root)[ORCHESTRATOR]["text"] == first["defaultText"]

    assert change(400, text="  ") == "Not saved: the prompt is empty."
    assert "over 50,000 characters" in change(400, text="x" * 50_001)
    assert change(400, restore=99) == "There is no version 99 of this prompt."
    assert root.post("/api/prompts/nobody.instructions", json={"text": "x"}).status_code == 404
    assert root.post("/api/prompts/finance.description", json={"restore": 1}).status_code == 400  # another prompt's
    assert len(db.list_prompt_versions(ORCHESTRATOR)) == 4


def test_a_turn_uses_the_saved_prompts_and_its_trace_says_which(root: httpx.Client, world: World) -> None:
    template = "You are the orchestrator. Yours:\n{{agents}}\nBe brief."
    root.post(f"/api/prompts/{ORCHESTRATOR}", json={"text": template})
    root.post("/api/prompts/finance.description", json={"text": "Money."})
    root.post("/api/prompts/finance.instructions", json={"text": "You count money."})
    ask(root, "Revenue?")

    orchestrator, finance = world.model_requests[0], world.model_requests[1]
    system = orchestrator["messages"][0]["content"]
    assert system.startswith("You are the orchestrator. Yours:\n- finance: Money.\n- nordsec_base: Answers general")
    assert system.endswith("\nBe brief.")
    assert orchestrator["tools"][0]["function"]["description"] == "Money."
    assert finance["messages"][0]["content"] == "You count money."

    spans = {span["name"]: span for span in db.list_turns("c1")[0]["spans"] if span["kind"] == "agent"}
    assert spans["orchestrator"]["input"] == {"instructions": system}
    assert spans["orchestrator"]["attrs"]["channel"] == "ui"
    versions = spans["orchestrator"]["attrs"]["promptVersions"]
    assert (versions[ORCHESTRATOR], versions["finance.instructions"], versions["nordsec_base.instructions"]) == (
        1,
        3,
        "default",
    )
    assert spans["finance"]["attrs"]["promptVersion"] == 3


@pytest.mark.parametrize(
    ("agent", "own_tool"), [("finance", "bq-finance_run_query"), ("nordsec_base", "bq-nordsec-base_run_query")]
)
def test_a_domain_agent_is_sent_to_the_context_files(
    ana: httpx.Client, world: World, agent: str, own_tool: str
) -> None:
    replies = iter([[call(agent, task="Revenue?")], "42", "42"])
    world.model = lambda messages: next(replies)
    ask(ana, "Revenue?")

    request = world.model_requests[1]
    assert [tool["function"]["name"] for tool in request["tools"]] == [own_tool]
    system = request["messages"][0]
    assert system["role"] == "system"
    # The data backend serves the context as files, starting at README.md, and no longer has the four tools.
    assert "`cat README.md`" in system["content"]
    removed = ("list_domains", "get_domain_context", "search_context", "load_sql_example")
    assert [name for name in removed if name in system["content"]] == []


def test_an_admins_edit_survives_a_changed_agent_file(
    root: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    edited, untouched = "finance.instructions", "nordsec_base.instructions"
    root.post(f"/api/prompts/{edited}", json={"text": "You count money."})
    root.post("/api/prompts/finance.description", json={"text": "Money."})

    next_release = tmp_path / "agents"  # with other defaults
    next_release.mkdir()
    for file in settings.agents_dir().glob("*.yaml"):
        agent = yaml.safe_load(file.read_text()) | {"routing_description": "The new description."}
        if agent["kind"] == "domain":
            agent["instructions"] = "The new default."
        (next_release / file.name).write_text(yaml.safe_dump(agent))
    monkeypatch.setenv("AGENTS_DIR", str(next_release))

    now = listed(root)
    assert (now[edited]["text"], now[edited]["version"]) == ("You count money.", 1)
    assert now[edited]["defaultText"] == "The new default."  # the page offers it
    assert (now[untouched]["text"], now[untouched]["version"]) == ("The new default.", "default")
    ask(root, "Revenue?")
    orchestrator, finance = (request["messages"][0]["content"] for request in world.model_requests[:2])
    assert "- finance: Money.\n- nordsec_base: The new description." in orchestrator
    assert finance == "You count money."

    root.post(f"/api/prompts/{edited}", json={})
    assert listed(root)[edited]["text"] == "The new default."


def test_the_tool_api_asks_for_no_charts(root: httpx.Client, world: World) -> None:
    world.model = lambda messages: "Fine."
    root.post("/api/agent", json={"message": "Hi"}, headers=KEY)
    ask(root, "Hi")
    api, ui = (request["messages"][0]["content"] for request in world.model_requests)
    assert "never write ```chart blocks" in api
    assert "never write ```chart blocks" not in ui


def test_agents_are_listed_even_when_the_prompt_forgets_them() -> None:
    assert prompts.with_agents("Be brief.\n", "- a: b") == "Be brief.\n\nAgents:\n- a: b"
