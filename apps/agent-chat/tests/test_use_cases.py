"""The server finds its use cases: the packages in USE_CASES_DIR (fixtures/use_cases here)."""

import asyncio
import hashlib
import sys
from pathlib import Path

import httpx
import pytest
from conftest import USE_CASES, sign_in
from standins import World
from test_chat import wait_for
from test_runs import over

from agent_chat.run import use_cases, workflows


def test_a_use_cases_workflow_is_there_when_the_server_has_started(visitor: httpx.Client) -> None:
    root = sign_in(visitor, "root@example.com")
    answer = root.post("/api/workflows/greeting/runs", json={"parameters": {"name": "Ana"}})
    assert answer.status_code == 202
    run = wait_for(lambda: over(answer.json()["runId"]))
    assert (run["status"], run["version"], run["steps"][0]["output"]) == ("succeeded", "1", "Hello, Ana!")

    # The step said what words.yaml says, and the run keeps which version of it that was.
    version = f"sha256:{hashlib.sha256((USE_CASES / 'greeting/words.yaml').read_bytes()).hexdigest()}"
    read = root.get(f"/api/runs/{run['id']}").json()
    assert read["context"] == [{"name": "words", "version": version, "values": {"greeting": "Hello"}}]


def test_use_cases_are_loaded_once(addresses: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USE_CASES_DIR", str(USE_CASES))
    before = dict(workflows._registered)
    # Not the folder without __init__.py.
    assert use_cases.load() == use_cases.load() == ["use_cases.greeting", "use_cases.morning_report"]
    assert workflows._registered == before  # the server had it already: a second start registers nothing twice
    assert sys.path.count(str(USE_CASES.parent)) == 1


@pytest.mark.parametrize("folder", ["nowhere", "empty"])
def test_no_folder_or_an_empty_one_means_no_use_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder: str
) -> None:
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("USE_CASES_DIR", str(tmp_path / folder))
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert use_cases.load() == []


def test_a_use_case_that_cannot_be_imported_stops_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from agent_chat import main  # not above: it reads UI_DIR, which conftest.py sets first

    (tmp_path / "broken_cases" / "half_done").mkdir(parents=True)
    (tmp_path / "broken_cases" / "half_done" / "__init__.py").write_text("from agent_chat.run import no_such_thing\n")
    monkeypatch.setenv("USE_CASES_DIR", str(tmp_path / "broken_cases"))
    monkeypatch.setattr(sys, "path", list(sys.path))

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(ImportError, match="no_such_thing"):
        asyncio.run(start())
