"""A workflow's settings: files in its use case's folder, read and checked by the platform when the workflow is
registered, given to its steps, and copied onto each run with their version (context/workflow_settings.py)."""

import asyncio
import hashlib
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field
from standins import World
from test_runs import ROOT, _until, over, restart

from agent_chat.core import db
from agent_chat.run import Settings, Step, StepContext, Workflow, workflows  # workflows: the runner's own module
from agent_chat.run.workflows import StartedBy


class Knobs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    limit: int = Field(ge=1)
    words: list[str] = []


class Seen:
    """What the steps of the workflow here were given, and whether the second one waits until the server stops."""

    def __init__(self) -> None:
        self.contexts: list[StepContext] = []
        self.hold = False


@pytest.fixture
def seen(world: World, monkeypatch: pytest.MonkeyPatch) -> Seen:
    """Workflows registered in a test are gone after it."""
    monkeypatch.setattr(workflows, "_registered", dict(workflows._registered))
    monkeypatch.setattr(workflows, "_loaded", dict(workflows._loaded))
    return Seen()


def tuned(file: Path, seen: Seen, schema: Any = Knobs) -> Workflow:
    async def first(context: StepContext) -> int:
        seen.contexts.append(context)
        return context.settings["knobs"].limit

    async def second(context: StepContext) -> int:
        seen.contexts.append(context)
        if seen.hold:
            await asyncio.sleep(60)
        return context.settings["knobs"].limit

    steps = (Step("first", first), Step("second", second))
    return Workflow("tuned", "1", steps, settings=(Settings("knobs", file, schema),))


def version(file: Path) -> str:
    return f"sha256:{hashlib.sha256(file.read_bytes()).hexdigest()}"


def carry_out(started_by: StartedBy = ROOT) -> dict[str, Any]:
    async def scenario() -> dict[str, Any]:
        run, _ = workflows.start("tuned", {}, started_by, "manual")
        return await _until(lambda: over(run["id"]))

    return asyncio.run(scenario())


def cut_short(seen: Seen) -> str:
    """The server goes away during the second step of a new run. Returns the run's id."""

    async def scenario() -> str:
        run, _ = workflows.start("tuned", {}, ROOT, "manual")
        await _until(lambda: len(seen.contexts) == 2)
        return run["id"]  # asyncio.run cancels what is still going on, as the server does when it stops

    seen.hold = True
    id = asyncio.run(scenario())
    seen.hold = False
    return id


def test_a_step_gets_the_checked_values_and_the_run_records_them(seen: Seen, tmp_path: Path) -> None:
    file = tmp_path / "knobs.yaml"
    file.write_text("limit: 3\nwords: [a, b]\n")
    workflows.register(tuned(file, seen))

    run = carry_out()
    assert (run["status"], run["steps"][-1]["output"]) == ("succeeded", 3)
    assert [context.settings for context in seen.contexts] == [{"knobs": Knobs(limit=3, words=["a", "b"])}] * 2
    recorded = {"name": "knobs", "version": version(file), "values": {"limit": 3, "words": ["a", "b"]}}
    assert run["context"] == [recorded]
    assert db.get_run(run["id"])["context"] == run["context"]


def test_a_resumed_run_uses_its_copy_after_the_file_changes(seen: Seen, tmp_path: Path) -> None:
    file = tmp_path / "knobs.yaml"
    file.write_text("limit: 1\n")
    workflow = tuned(file, seen)
    workflows.register(workflow)
    first = version(file)
    id = cut_short(seen)

    # A deploy changes the file, and the new process reads it when the use case registers its workflow again.
    file.write_text("limit: 2\n")
    workflows.register(workflow)
    run = restart(id)
    assert (run["status"], run["steps"][-1]["output"]) == ("succeeded", 1)
    assert [context.settings["knobs"].limit for context in seen.contexts] == [1, 1, 1]
    assert run["context"][0]["version"] == first

    later = carry_out()  # a new run gets the file as it is now
    assert (later["steps"][-1]["output"], later["context"][0]["version"]) == (2, version(file))


def test_a_run_without_a_copy_it_can_use_fails(seen: Seen, tmp_path: Path) -> None:
    file = tmp_path / "knobs.yaml"
    file.write_text("limit: 1\n")
    workflows.register(tuned(file, seen))
    id, _ = db.create_workflow_run("tuned", "1", "manual", ("person", ROOT.name, None), "{}", None)  # without a copy
    run = restart(id)
    problem = "The run has no copy of the settings knobs: it started without them."
    assert (run["status"], run["error"]) == ("failed", problem)

    class Stricter(Knobs):
        limit: int = Field(ge=5)

    id = cut_short(seen)
    file.write_text("limit: 5\n")  # a deploy with a schema that the run's copy doesn't meet, and the same version
    workflows._registered.pop("tuned")
    workflows.register(tuned(file, seen, Stricter))
    run = restart(id)
    assert (run["status"], run["error"]) == (
        "failed",
        "The run's copy of knobs: limit: Input should be greater than or equal to 5",
    )
    assert len(seen.contexts) == 2  # no step ran after the restart


def test_a_strict_date_reaches_a_run_and_a_resumed_run(seen: Seen, tmp_path: Path) -> None:
    class Dated(Knobs):
        since: date

    file = tmp_path / "knobs.yaml"
    file.write_text("limit: 1\nsince: 2026-01-01\n")
    workflow = tuned(file, seen, Dated)
    workflows.register(workflow)  # YAML gives a date; JSON, where the run keeps it, gives a string

    run = carry_out()
    assert run["status"] == "succeeded"
    assert run["context"][0]["values"]["since"] == "2026-01-01"
    assert [context.settings["knobs"].since for context in seen.contexts] == [date(2026, 1, 1)] * 2

    seen.contexts.clear()
    id = cut_short(seen)
    run = restart(id)
    assert run["status"] == "succeeded"
    assert [context.settings["knobs"].since for context in seen.contexts] == [date(2026, 1, 1)] * 3


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (None, r"knobs\.yaml: No such file or directory"),
        ("limit: 0\n", r"knobs\.yaml: limit: Input should be greater than or equal to 1"),
        ("limit: '3'\n", r"knobs\.yaml: limit: Input should be a valid integer"),
        ("limit: 3\nlimits: 4\n", r"knobs\.yaml: limits: Extra inputs are not permitted"),
        ("words: [a]\n", r"knobs\.yaml: limit: Field required"),
        ("limit: [\n", r"knobs\.yaml: not YAML"),
    ],
)
def test_settings_that_cannot_be_read_or_checked_stop_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: str | None, problem: str
) -> None:
    from agent_chat import main  # not above: it reads UI_DIR, which conftest.py sets first

    folder = tmp_path / f"knob_cases_{abs(hash(content))}" / "knobbed"  # a package name of its own for each case
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text(
        "from pathlib import Path\n"
        "from pydantic import BaseModel, ConfigDict, Field\n"
        "from agent_chat.run import Settings, Step, Workflow, register\n"
        "class Knobs(BaseModel):\n"
        "    model_config = ConfigDict(extra='forbid', strict=True)\n"
        "    limit: int = Field(ge=1)\n"
        "    words: list[str] = []\n"
        "async def nothing(context):\n"
        "    return None\n"
        "register(Workflow('knobbed', '1', (Step('nothing', nothing),),\n"
        "    settings=(Settings('knobs', Path(__file__).with_name('knobs.yaml'), Knobs),)))\n"
    )
    if content is not None:
        (folder / "knobs.yaml").write_text(content)
    monkeypatch.setenv("USE_CASES_DIR", str(folder.parent))
    monkeypatch.setattr(sys, "path", list(sys.path))

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(workflows.SettingsError, match=rf"^Workflow knobbed: .*{problem}"):
        asyncio.run(start())
    assert "knobbed" not in workflows._registered


def test_two_settings_of_a_workflow_need_names_of_their_own(tmp_path: Path) -> None:
    same = Settings("knobs", tmp_path / "knobs.yaml", Knobs)
    with pytest.raises(ValueError, match="two settings with the same name"):
        Workflow("tuned", "1", (Step("first", lambda context: None),), settings=(same, same))  # type: ignore[arg-type]
