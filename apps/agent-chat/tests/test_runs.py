import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import openai
import pytest
from conftest import sign_in
from fastapi import Response
from standins import ERRAND, World
from test_chat import KEY, ask, question, slow_finance, wait_for, watch_until

from agent_chat.core import db
from agent_chat.entrypoints import run_api
from agent_chat.gateways import Completion, complete
from agent_chat.run import workflows
from agent_chat.run.workflows import GiveUp, RunsAs, StartedBy, Step, StepContext, Workflow

ROOT = StartedBy("person", "root@example.com", "id-of-root@example.com")  # an admin


def over(id: str) -> Any:
    return (run := db.get_run(id)) and run["status"] not in ("queued", "running") and run


async def _until(done: Callable[[], Any]) -> Any:
    for _ in range(500):
        if found := done():
            return found
        await asyncio.sleep(0.01)
    raise AssertionError("it never happened")


def carry_out(parameters: dict[str, Any] | None = None, started_by: StartedBy = ROOT) -> dict[str, Any]:
    """A run of the errand, once it is over."""

    async def scenario() -> dict[str, Any]:
        run, _ = workflows.start("errand", parameters or {}, started_by, "manual")
        return await _until(lambda: over(run["id"]))

    return asyncio.run(scenario())


def cut_short(world: World, step: str, started_by: StartedBy = ROOT) -> str:
    """The server goes away during this step of a new run. Returns the run's id."""
    usual = world.errand.get(step)
    world.errand[step] = lambda context: asyncio.sleep(60)

    async def scenario() -> str:
        run, _ = workflows.start("errand", {"n": 1}, started_by, "manual")
        await _until(lambda: world.errand_steps and any(s["name"] == step for s in db.get_run(run["id"])["steps"]))
        return run["id"]  # asyncio.run cancels what is still going on, as the server does when it stops

    id = asyncio.run(scenario())
    if usual:
        world.errand[step] = usual
    else:
        del world.errand[step]
    assert (db.get_run(id)["status"], db.get_run(id)["steps"][-1]["status"]) == ("running", "running")
    return id


def restart(id: str, may_run: Callable[[StartedBy], bool] = lambda _: True) -> dict[str, Any]:
    """A new process, until it is done with the run."""
    db._open.cache_clear()

    async def scenario() -> dict[str, Any]:
        workflows.resume_unfinished(may_run)
        return await _until(lambda: over(id))

    return asyncio.run(scenario())


def attempts(run: dict[str, Any]) -> list[tuple[str, int, str]]:
    return [(step["name"], step["attempt"], step["status"]) for step in run["steps"]]


def test_steps_run_in_order_and_get_earlier_results(world: World) -> None:
    world.errand = {"fetch": lambda _: {"leads": ["a", "b"]}, "send": lambda context: len(context.results["fetch"])}
    run = carry_out({"market": "LT"})

    assert (run["status"], run["error"]) == ("succeeded", None)
    assert (run["kind"], run["name"], run["version"], run["trigger"]) == ("workflow", "errand", "1", "manual")
    assert (run["runsAsKind"], run["runsAs"], run["runsAsSubject"]) == ("person", ROOT.name, ROOT.subject)
    assert (run["startedByKind"], run["startedBy"], run["startedBySubject"]) == ("person", ROOT.name, ROOT.subject)
    assert run["createdAt"] <= run["startedAt"] <= run["endedAt"]
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "succeeded"), ("report", 1, "succeeded")]
    assert [step["position"] for step in run["steps"]] == [1, 2, 3]
    assert [step["output"] for step in run["steps"]] == [{"leads": ["a", "b"]}, 1, "report done"]
    before = {"fetch": {"leads": ["a", "b"]}, "send": 1}
    assert run["steps"][2]["input"] == {"parameters": {"market": "LT"}, "results": before}

    report = world.errand_steps[2]
    assert (report.run_id, report.runs_as) == (run["id"], RunsAs("person", ROOT.name, ROOT.subject))
    assert (report.parameters, report.results) == ({"market": "LT"}, before)
    assert report.idempotency_key == run["steps"][2]["idempotencyKey"] == f"{run['id']}:report"


def test_a_step_cannot_change_what_others_get(world: World) -> None:
    def greedy(context: StepContext) -> str:
        context.parameters.clear()
        context.results["fetch"].append("mine")
        if context.attempt == 1:
            raise ValueError("again")
        return "sent"

    world.errand = {"fetch": lambda _: [], "send": greedy}
    run = carry_out({"n": 1})
    assert run["status"] == "succeeded"
    assert run["steps"][-1]["input"] == {"parameters": {"n": 1}, "results": {"fetch": [], "send": "sent"}}


def test_a_failing_step_is_tried_again(world: World) -> None:
    def flaky(context: StepContext) -> str:
        context.add_usage(input_tokens=10, output_tokens=1)
        if context.attempt < 3:
            raise ConnectionError(f"no luck {context.attempt}")
        return "at last"

    world.errand["fetch"] = flaky
    run = carry_out()
    assert run["status"] == "succeeded"
    assert attempts(run)[:4] == [("fetch", 1, "failed"), ("fetch", 2, "failed"), ("fetch", 3, "succeeded"),
                                 ("send", 1, "succeeded")]  # fmt: skip
    assert run["steps"][0]["error"] == "ConnectionError: no luck 1"
    assert len({step["idempotencyKey"] for step in run["steps"][:3]}) == 1
    assert (run["inputTokens"], run["outputTokens"]) == (30, 3)  # failed attempts count too


def test_the_wait_between_attempts_doubles(world: World, monkeypatch: Any) -> None:
    waits, sleep, loops = [], asyncio.sleep, []
    world.errand["fetch"] = lambda _: 1 / 0

    async def scenario() -> None:
        loops.append(asyncio.get_running_loop())
        run, _ = workflows.start("errand", {}, ROOT, "manual")
        while not over(run["id"]):
            await sleep(0.01)

    async def noted(seconds: float) -> None:
        if asyncio.get_running_loop() in loops:
            waits.append(seconds)
        else:  # the servers, on their own threads
            await sleep(seconds)

    monkeypatch.setattr(asyncio, "sleep", noted)
    asyncio.run(scenario())
    assert waits == [0.01, 0.02]


def test_a_step_that_takes_too_long_fails(world: World) -> None:
    world.errand["send"] = lambda context: asyncio.sleep(60)
    run = carry_out()
    assert (run["status"], run["error"]) == ("failed", "send: timed out after 0.3 s")
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "failed"), ("send", 2, "failed")]


def test_a_failing_step_ends_the_run(world: World) -> None:
    world.errand["send"] = lambda _: 1 / 0
    run = carry_out()
    assert (run["status"], run["error"]) == ("failed", "send: ZeroDivisionError: division by zero")
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "failed"), ("send", 2, "failed")]
    assert run["endedAt"] and all(step["endedAt"] for step in run["steps"])


def _give_up(_: StepContext) -> None:
    raise GiveUp("no such market")


def _cancelled_inside(_: StepContext) -> None:
    raise asyncio.CancelledError


@pytest.mark.parametrize(
    ("does", "tries", "error"),
    [
        (_give_up, 1, "no such market"),
        (lambda _: object(), 1, "can't be stored as JSON"),
        (lambda _: float("nan"), 1, "can't be stored as JSON"),
        (lambda _: "x" * workflows.MAX_JSON, 1, "at most 262144 characters"),
        (_cancelled_inside, 3, "CancelledError"),
    ],
)
def test_what_is_and_is_not_tried_again(world: World, does: Any, tries: int, error: str) -> None:
    """A result that can't be stored whole fails the step: a resumed run would go on with something else."""
    world.errand["fetch"] = does
    run = carry_out()
    assert run["status"] == "failed"
    assert error in run["error"]
    assert attempts(run) == [("fetch", i + 1, "failed") for i in range(tries)]


def test_a_large_input_is_not_stored(world: World) -> None:
    world.errand = {"fetch": lambda _: "x" * 200_000, "send": lambda _: "y" * 200_000}
    run = carry_out()
    assert run["status"] == "succeeded"
    assert run["steps"][2]["input"] == {"tooLargeToStore": pytest.approx(400_000, abs=200)}
    assert len(world.errand_steps[2].results["fetch"]) == 200_000  # the step still gets all of it


def test_a_resumed_run_does_not_repeat_what_succeeded(world: World) -> None:
    world.errand["fetch"] = lambda _: ("lead", "\ud83d")
    id = cut_short(world, "send")
    run = restart(id)

    assert run["status"] == "succeeded"
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "interrupted"), ("send", 2, "succeeded"),
                             ("report", 1, "succeeded")]  # fmt: skip
    assert run["steps"][1]["error"] == "the server restarted during this step"
    first, again = [context for context in world.errand_steps if context.idempotency_key == f"{id}:send"]
    assert again == replace(first, attempt=2)  # the same key, parameters and results, whether stored or just made
    assert sum(context.idempotency_key == f"{id}:fetch" for context in world.errand_steps) == 1


def test_a_run_that_was_only_queued_is_resumed(world: World) -> None:
    id, _ = db.create_workflow_run("errand", "1", "manual", ("person", ROOT.name, None), "{}", None)
    assert restart(id)["status"] == "succeeded"


def test_failures_before_a_restart_still_count(world: World) -> None:
    id = cut_short(world, "send")
    db.finish_step(db._run("SELECT id FROM steps WHERE name = 'send'")[0]["id"], "failed", None, "no luck")
    world.errand["send"] = lambda _: 1 / 0
    assert attempts(restart(id))[1:] == [("send", 1, "failed"), ("send", 2, "failed")]


def test_a_step_that_keeps_bringing_the_server_down_is_given_up(world: World) -> None:
    id = cut_short(world, "send")
    for number in (2, 3):
        db._open.cache_clear()
        db.insert_step(id, "send", 2, number, f"{id}:send", "{}")
    run = restart(id)
    assert (run["status"], run["error"]) == ("failed", "send: interrupted by 3 restarts")
    assert attempts(run)[-1] == ("send", 3, "interrupted")


@pytest.mark.parametrize("change", ["version", "gone", "access"])
def test_a_run_that_cannot_go_on_after_a_restart_fails(world: World, monkeypatch: Any, change: str) -> None:
    id = cut_short(world, "send")
    registered = {"version": {"errand": replace(ERRAND, version="2")}, "gone": {}, "access": {"errand": ERRAND}}
    monkeypatch.setattr(workflows, "_registered", registered[change])
    run = restart(id, lambda started_by: started_by != ROOT)
    reasons = {
        "version": "the server restarted with version 2 of the workflow, not 1",
        "gone": "the server restarted, and there is no workflow errand any more",
        "access": "the server restarted, and root@example.com may no longer run this workflow",
    }
    assert (run["status"], run["error"]) == ("failed", reasons[change])
    assert len(world.errand_steps) == 2


def test_a_program_taken_off_a_workflows_list_is_not_resumed(world: World, monkeypatch: Any) -> None:
    program = StartedBy("api_key", "evals")
    listed = {"errand": replace(ERRAND, allowed_api_keys=("evals",))}
    monkeypatch.setattr(workflows, "_registered", listed)
    kept = cut_short(world, "send", program)
    assert restart(kept, run_api.may_still_run)["status"] == "succeeded"

    world.errand_steps.clear()
    dropped = cut_short(world, "send", program)
    monkeypatch.setattr(workflows, "_registered", {"errand": ERRAND})
    run = restart(dropped, run_api.may_still_run)  # its key is still in API_KEYS
    assert run["status"] == "failed"
    assert run["error"] == "the server restarted, and evals may no longer run this workflow"
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "interrupted")]


def test_who_may_still_run(world: World, monkeypatch: Any) -> None:
    """Whoever can still come in. Which workflows are theirs to start is the workflow's to say."""
    program, ana = StartedBy("api_key", "evals"), StartedBy("person", "ana@example.com")
    assert [run_api.may_still_run(who) for who in (ROOT, program, ana)] == [True] * 3
    assert (ERRAND.open_to(ROOT), ERRAND.open_to(ana), ERRAND.open_to(program)) == (True, False, False)  # an admin
    monkeypatch.setenv("API_KEYS", "other:key-2")
    monkeypatch.setenv("OIDC_ALLOWED_DOMAIN", "example.org")
    assert [run_api.may_still_run(who) for who in (ROOT, program, ana)] == [False] * 3


def test_an_admin_who_is_one_no_longer_is_not_resumed(world: World, monkeypatch: Any) -> None:
    id = cut_short(world, "send")
    monkeypatch.setenv("ADMIN_EMAILS", "bo@example.com")
    run = restart(id, run_api.may_still_run)  # root may still sign in
    assert (run["status"], run["error"]) == (
        "failed",
        "the server restarted, and root@example.com may no longer run this workflow",
    )


def test_the_same_idempotency_key_gives_the_same_run(world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("ADMIN_EMAILS", "root@example.com,evals")  # a person with the name of an API key

    async def scenario() -> None:
        def start(who: StartedBy, key: str | None, name: str = "errand") -> tuple[str, bool]:
            run, new = workflows.start(name, {"text": ""}, who, "manual", key)
            return run["id"], new

        first, new = start(ROOT, "monday")
        assert new
        assert start(ROOT, "monday") == (first, False)
        await _until(lambda: over(first))
        assert start(ROOT, "monday") == (first, False)
        others = [
            start(ROOT, "tuesday"),
            start(ROOT, None),
            start(ROOT, None),
            start(ROOT, "monday", "word-count"),
            start(StartedBy("person", "evals"), "monday", "word-count"),
            start(StartedBy("api_key", "evals"), "monday", "word-count"),
        ]
        assert all(new for _, new in others)
        assert len({first, *(id for id, _ in others)}) == 7
        for id, _ in others:
            await _until(lambda id=id: over(id))
        assert sum(context.run_id == first for context in world.errand_steps) == 3

    asyncio.run(scenario())


def test_a_step_does_each_of_its_items_once(world: World) -> None:
    made: list[str] = []

    async def item(name: str) -> Any:
        made.append(name)
        return (name, len(made))

    async def fetch(context: StepContext) -> Any:
        first = await context.once("a", lambda: item("a"))
        if context.attempt == 1:
            raise ConnectionError("no luck")
        return [first, await context.once("b", lambda: item("b")), await context.once("b", lambda: item("b again"))]

    async def send(context: StepContext) -> Any:
        return await context.once("a", lambda: item("send's a"))  # an item is its step's

    world.errand = {"fetch": fetch, "send": send}
    run = carry_out()
    assert attempts(run)[:3] == [("fetch", 1, "failed"), ("fetch", 2, "succeeded"), ("send", 1, "succeeded")]
    assert made == ["a", "b", "send's a"]
    # As it was stored, whether just made or read back: a list, not the tuple.
    assert [step["output"] for step in run["steps"][1:3]] == [[["a", 1], ["b", 2], ["b", 2]], ["send's a", 3]]

    kept = db._run("SELECT idempotency_key, run_id, output FROM step_items ORDER BY created_at, idempotency_key")
    assert [(row["idempotency_key"], row["run_id"]) for row in kept] == [
        (f"{run['id']}:fetch:a", run["id"]),
        (f"{run['id']}:fetch:b", run["id"]),
        (f"{run['id']}:send:a", run["id"]),
    ]
    db.delete_run(run["id"])
    assert db._run("SELECT * FROM step_items") == []


def test_an_items_result_must_be_json_and_a_failed_item_is_not_kept(world: World) -> None:
    async def broken() -> Any:
        raise ConnectionError("no luck")

    async def unstorable() -> Any:
        return object()

    async def fetch(context: StepContext) -> Any:
        try:
            await context.once("a", broken)
        except ConnectionError:
            return await context.once("a", unstorable)

    world.errand["fetch"] = fetch
    run = carry_out()
    assert (run["status"], attempts(run)) == ("failed", [("fetch", 1, "failed")])
    assert "The result of a can't be stored as JSON" in run["error"]
    assert db._run("SELECT * FROM step_items") == []


def test_a_resumed_step_does_not_repeat_its_items(world: World) -> None:
    made: list[str] = []

    async def item(name: str) -> str:
        made.append(name)
        return name.upper()

    async def send(context: StepContext) -> Any:
        done = [await context.once(name, lambda name=name: item(name)) for name in ("a", "b")]
        await world.errand["wait"](context)
        return done

    world.errand = {"send": send, "wait": lambda _: asyncio.sleep(60)}

    async def scenario() -> str:
        run, _ = workflows.start("errand", {}, ROOT, "manual")
        await _until(lambda: len(made) == 2)
        return run["id"]  # asyncio.run cancels what is still going on, as the server does when it stops

    id = asyncio.run(scenario())
    world.errand["wait"] = lambda _: asyncio.sleep(0)
    run = restart(id)
    assert attempts(run)[1:3] == [("send", 1, "interrupted"), ("send", 2, "succeeded")]
    assert (run["steps"][2]["output"], made) == (["A", "B"], ["a", "b"])


def test_a_step_calls_the_model_through_the_platform(world: World) -> None:
    """With `complete`, which is all that a use case gets of the gateways."""
    world.model = lambda messages: f"You said {messages[-1]['content']}"
    hi = [{"role": "user", "content": "hi"}]
    assert asyncio.run(complete(hi)) == Completion("You said hi", input_tokens=10, output_tokens=2)
    assert asyncio.run(complete(hi, "another-model")).text == "You said hi"
    usual, named = world.model_requests
    assert (usual["model"], named["model"]) == ("a-model", "another-model")
    assert usual["messages"] == hi and not usual.get("stream") and "tools" not in usual
    assert {request["headers"]["authorization"] for request in world.model_requests} == {"Bearer model-key"}

    world.model = lambda messages: Response("broken", 400)
    with pytest.raises(openai.BadRequestError):
        asyncio.run(complete(hi))


def test_what_a_workflow_must_have() -> None:
    step = ERRAND.steps[0]
    for steps, name in (((), "x"), ((step, step), "x"), ((step,), "A name")):
        with pytest.raises(ValueError):
            Workflow(name, "1", steps)
    with pytest.raises(ValueError):
        Step("fetch", step.run, attempts=0)
    with pytest.raises(ValueError):
        workflows.register(replace(ERRAND, version="2"))


# Chat turns


def the_run(client: httpx.Client) -> dict[str, Any]:
    [listed] = client.get("/api/runs").json()["runs"]
    run = client.get(f"/api/runs/{listed['id']}").json()
    assert run == listed | {"parameters": {}, "context": [], "steps": []}
    return run


def test_a_chat_turn_is_recorded_as_a_run(ana: httpx.Client, world: World) -> None:
    ask(ana, "What was revenue?")
    run, [turn] = the_run(ana), db.list_turns("c1")
    assert run["id"] == run["turnId"] == turn["id"]
    assert (run["kind"], run["name"], run["trigger"], run["conversationId"]) == ("chat", "orchestrator", "chat", "c1")
    assert (run["runsAsKind"], run["runsAs"], run["runsAsSubject"]) == (
        "person",
        "ana@example.com",
        "id-of-ana@example.com",
    )
    assert (run["status"], run["error"], run["startedAt"]) == ("succeeded", None, turn["startedAt"])
    assert run["endedAt"] >= run["startedAt"]
    assert (run["inputTokens"], run["outputTokens"]) == (40, 8)  # four model calls


def test_the_usage_of_a_hosted_agent_counts(ana: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("NEXOS_APPS_AGENT_ID", "agent-1")
    monkeypatch.setenv("NEXOS_AGENT_API_KEY", "agent-key")
    asks = [{"name": "apps_data", "arguments": '{"task": "Installs?"}'}]
    world.model = lambda messages: "Done." if messages[-1]["role"] == "tool" else asks
    ask(ana, "Installs?")
    assert (the_run(ana)["inputTokens"], the_run(ana)["outputTokens"]) == (21, 4)


def test_a_failed_turn_is_a_failed_run(ana: httpx.Client, world: World) -> None:
    world.model = lambda messages: Response("broken", 400)
    error = ask(ana, "Hi")[-1]["errorText"]
    assert (the_run(ana)["status"], the_run(ana)["error"]) == ("failed", error)


def test_a_stopped_turn_is_a_cancelled_run(ana: httpx.Client, world: World) -> None:
    slow_finance(world)
    watch_until(ana, "word word", "POST", "/api/chat", json=question("Revenue?"))
    assert the_run(ana)["status"] == "running"
    ana.post("/api/chat/c1/stop")
    run = wait_for(lambda: over(db.list_turns("c1")[0]["id"]))
    assert (run["status"], run["error"]) == ("cancelled", "stopped by the user")


def test_a_turn_that_died_with_the_server_is_a_failed_run(world: World) -> None:
    db.create_conversation("c1", "ana@example.com", "Q")
    db.insert_turn("t1", "c1", "ana@example.com", "ui", "Q")
    db.insert_turn("t2", "c1", "ana@example.com", "ui", "Q")
    db.finish_turn("t2", "A", None)
    db._open.cache_clear()  # a new process
    run = db.get_run("t1")
    assert (run["status"], run["error"]) == ("failed", "the server restarted during this turn")
    assert run["endedAt"]
    assert db.get_run("t2")["status"] == "succeeded"
    assert db.unfinished_workflow_runs() == []


def test_a_turn_and_its_run_are_stored_together(world: World) -> None:
    db.create_conversation("c1", "ana@example.com", "Q")
    db._run("INSERT INTO runs (id, kind, name, trigger, runs_as_kind, runs_as, status, created_at) "
            "VALUES ('t1', 'workflow', 'x', 'api', 'api_key', 'x', 'failed', 1)")  # fmt: skip
    with pytest.raises(Exception, match="UNIQUE"):
        db.insert_turn("t1", "c1", "ana@example.com", "ui", "Q")
    assert db.list_turns("c1") == []


def test_deleting_a_conversation_deletes_its_runs(ana: httpx.Client, world: World) -> None:
    ask(ana, "What was revenue?")
    ana.delete("/api/conversations/c1")
    assert ana.get("/api/runs").json() == {"runs": []}


def test_a_tool_api_call_runs_as_the_program(visitor: httpx.Client, world: World) -> None:
    id = visitor.post("/api/agent", json={"message": "Revenue?"}, headers=KEY).json()["runId"]
    run = db.get_run(id)
    assert (run["trigger"], run["runsAsKind"], run["runsAs"], run["runsAsSubject"]) == ("api", "api_key", "evals", None)


# The endpoints

START = "/api/workflows/word-count/runs"
TEXT = {"parameters": {"text": "to be or not"}}


def test_an_admin_starts_a_workflow_and_reads_it(visitor: httpx.Client) -> None:
    root = sign_in(visitor, "root@example.com")
    answer = root.post(START, json=TEXT)
    assert answer.status_code == 202
    id = answer.json()["runId"]
    wait_for(lambda: over(id))
    run = root.get(f"/api/runs/{id}").json()
    assert (run["status"], run["trigger"], run["runsAs"]) == ("succeeded", "manual", "root@example.com")
    assert run["parameters"] == {"text": "to be or not"}
    assert run["steps"][1]["output"] == {"words": 4, "longest": "not"}


def test_a_program_starts_a_workflow(visitor: httpx.Client, monkeypatch: Any) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    first = visitor.post(START, json=TEXT | {"idempotencyKey": "monday"}, headers=KEY)
    id = first.json()["runId"]
    assert first.status_code == 202
    run = wait_for(lambda: over(id))
    assert (run["trigger"], run["runsAsKind"], run["runsAs"]) == ("api", "api_key", "evals")

    again = visitor.post(START, json=TEXT | {"idempotencyKey": "monday"}, headers=KEY)
    assert (again.status_code, again.json()) == (200, {"runId": id, "status": "succeeded"})
    another = {"authorization": "Bearer key-2"}
    other = visitor.post(START, json=TEXT | {"idempotencyKey": "monday"}, headers=another)
    assert other.status_code == 202 and other.json()["runId"] != id
    wait_for(lambda: over(other.json()["runId"]))


def test_who_may_start_a_workflow(visitor: httpx.Client, monkeypatch: Any) -> None:
    def status(**request: Any) -> int:
        return visitor.post(request.pop("path", START), **{"json": TEXT} | request).status_code

    assert status() == 401
    assert status(headers={"authorization": "Bearer wrong"}) == 401
    sign_in(visitor)
    assert status() == 404  # no admin
    sign_in(visitor, "root@example.com")
    assert status(headers={"sec-fetch-site": "same-site"}) == 403
    assert status(headers={"authorization": "Bearer wrong"}) == 401  # the session doesn't stand in for a wrong key
    assert status(path="/api/workflows/nothing/runs") == status(path="/api/workflows/nothing/runs", headers=KEY) == 404
    assert status(path="/api/workflows/errand/runs", headers=KEY) == 404  # it names no API keys
    monkeypatch.setenv("API_KEYS", "evals:key-1,third:key-3")
    assert status(headers={"authorization": "Bearer key-3"}) == 404  # it names others
    assert db.list_runs() == []
    assert status(path="/api/workflows/errand/runs") == 202  # an admin may start any
    wait_for(lambda: over(db.list_runs()[0]["id"]))


def test_an_admin_deletes_a_workflow_run_that_is_over(visitor: httpx.Client, world: World) -> None:
    world.model = lambda messages: "Hello."
    ask(sign_in(visitor), "Hi")
    chat = db.list_turns("c1")[0]["id"]
    gone, kept = [visitor.post(START, json=TEXT, headers=KEY).json()["runId"] for _ in range(2)]
    for id in (gone, kept):
        wait_for(lambda id=id: over(id))
    unfinished, _ = db.create_workflow_run("errand", "1", "manual", ("person", ROOT.name, None), "{}", None)

    def status(id: str, **request: Any) -> int:
        return visitor.delete(f"/api/runs/{id}", **request).status_code

    assert status(gone) == status(chat) == 404  # no admin
    visitor.cookies.clear()
    assert status(gone) == status(gone, headers={"authorization": "Bearer key-1"}) == 401
    assert status(gone, headers=KEY) == 403  # not from the app's own pages
    root = sign_in(visitor, "root@example.com")
    assert status(gone, headers={"sec-fetch-site": "same-site"}) == 403
    assert status("none") == status(chat) == 404  # a turn's run goes with its conversation
    assert status(unfinished) == 409
    db.start_run(unfinished)
    assert status(unfinished) == 409
    assert len(db.list_runs()) == 4

    assert status(gone) == 200
    assert root.get(f"/api/runs/{gone}").status_code == status(gone) == 404
    assert {run["id"] for run in db.list_runs()} == {chat, kept, unfinished}
    assert {row["run_id"] for row in db._run("SELECT run_id FROM steps")} == {kept}
    db.finish_run(unfinished, "failed", "no luck")
    assert status(unfinished) == 200


def test_bad_starts(visitor: httpx.Client) -> None:
    for body, expected in (
        ({"parameters": []}, 422),
        ({"idempotencyKey": ""}, 422),
        ({"idempotency_key": "monday"}, 422),
        ({"parameters": {"text": "x" * workflows.MAX_JSON}}, 400),
    ):
        assert visitor.post(START, json=body, headers=KEY).status_code == expected
    nan = json.dumps({"parameters": {"text": float("nan")}})
    assert visitor.post(START, content=nan, headers=KEY | {"content-type": "application/json"}).status_code == 400
    assert db.list_runs() == []


def test_people_read_their_own_runs_and_admins_all(visitor: httpx.Client, world: World) -> None:
    world.model = lambda messages: "Hello."
    assert visitor.get("/api/runs").status_code == visitor.get("/api/runs/x").status_code == 401
    assert visitor.get("/api/runs", headers=KEY).status_code == 401  # the list is for people only

    ask(sign_in(visitor), "Hi", "anas")
    ask(sign_in(visitor, "bo@example.com"), "Hi", "bos")
    program = visitor.post(START, json=TEXT, headers=KEY).json()["runId"]
    wait_for(lambda: over(program))
    # A program can't pass for a person by its key's name.
    db.create_workflow_run("errand", "1", "api", ("api_key", "bo@example.com", None), "{}", None)
    [ana, bo] = [db.list_turns(id)[0]["id"] for id in ("anas", "bos")]

    assert [run["id"] for run in visitor.get("/api/runs").json()["runs"]] == [bo]
    assert visitor.get(f"/api/runs/{bo}").status_code == 200
    for other in (ana, program, "none"):
        assert visitor.get(f"/api/runs/{other}").status_code == 404
    assert visitor.get("/api/runs?kind=workflow").json()["runs"] == []

    root = sign_in(visitor, "root@example.com")

    def listed(query: str) -> set[str]:
        return {run["id"] for run in root.get(f"/api/runs?{query}").json()["runs"]}

    assert len(listed("")) == 4
    assert listed("kind=chat") == {ana, bo}
    assert listed("kind=workflow&status=succeeded") == {program}
    assert len(listed("status=queued")) == 1
    assert listed("status=failed") == set()
    assert root.get("/api/runs?status=lost").status_code == 422
    assert "parameters" not in root.get("/api/runs").json()["runs"][0]
    assert root.get(f"/api/runs/{ana}").status_code == 200


def test_a_program_reads_its_own_runs(visitor: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2,ana@example.com:key-3")
    others, anas = {"authorization": "Bearer key-2"}, {"authorization": "Bearer key-3"}
    world.model = lambda messages: "Hello."
    mine = visitor.post(START, json=TEXT, headers=KEY).json()["runId"]
    theirs = visitor.post(START, json=TEXT, headers=others).json()["runId"]
    asked = visitor.post("/api/agent", json={"message": "Hi"}, headers=KEY).json()["runId"]
    for id in (mine, theirs):
        wait_for(lambda id=id: over(id))

    run = visitor.get(f"/api/runs/{mine}", headers=KEY)
    assert run.status_code == 200
    assert (run.json()["status"], run.json()["runsAs"]) == ("succeeded", "evals")
    assert run.json()["steps"][1]["output"] == {"words": 4, "longest": "not"}  # the result it started the run for
    assert visitor.get(f"/api/runs/{asked}", headers=KEY).json()["kind"] == "chat"  # its tool API turns too

    def status(id: str, **request: Any) -> int:
        return visitor.get(f"/api/runs/{id}", **request).status_code

    assert status(theirs, headers=KEY) == status(mine, headers=others) == status("none", headers=KEY) == 404
    assert status(mine) == 401
    assert status(mine, headers={"authorization": "Bearer wrong"}) == 401
    # A key is no person and a person no key, whatever the names.
    ask(sign_in(visitor), "Hi", "anas")
    turn = db.list_turns("anas")[0]["id"]
    assert status(turn) == 200
    assert status(turn, headers=anas) == status(mine) == 404
    sign_in(visitor, "root@example.com")
    assert status(mine) == 200
    assert (
        status(mine, headers={"authorization": "Bearer wrong"}) == 401
    )  # the session doesn't stand in for a wrong key
    assert status(mine, headers=others) == 404  # nor an admin's session for another program's key
