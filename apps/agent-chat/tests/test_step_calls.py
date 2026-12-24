"""What a workflow's step reaches through the platform: gateway tools with `context.call_tool`, as what the run runs
as, and how those calls and the step's model calls are recorded."""

import asyncio
import json
from dataclasses import replace
from typing import Any

import httpx
import openai
import pytest
from conftest import sign_in
from fastapi import Response
from standins import ERRAND, World
from test_chat import KEY, wait_for
from test_runs import ROOT, _until, attempts, carry_out, over, restart

from agent_chat.core import db
from agent_chat.gateways import ToolError, complete
from agent_chat.run import workflows
from agent_chat.run.workflows import RunsAs, StartedBy, StepContext

PROGRAM = StartedBy("api_key", "evals")
ACME = {"customer": "acme", "open_deals": 3}
START = "/api/workflows/errand/runs"


@pytest.fixture(autouse=True)
def open_to_the_program(monkeypatch: pytest.MonkeyPatch) -> None:
    errand = replace(ERRAND, allowed_api_keys=("evals", "other"), allowed_people=("evals",))
    monkeypatch.setattr(workflows, "_registered", {"errand": errand})


def lookup(customer: str = "acme") -> Any:
    return lambda context: context.call_tool("crm_lookup", {"customer": customer})


async def say_hi(context: StepContext) -> str:
    return (await complete([{"role": "user", "content": "hi"}])).text


def spans(run: dict[str, Any], step: int = 0) -> list[dict[str, Any]]:
    """Of one attempt at a step, as the run is read with its trace."""
    return db.get_run(run["id"], spans=True)["steps"][step]["spans"]


def gateway_calls(world: World) -> list[dict[str, Any]]:
    return [request for request in world.gateway_requests if request["body"].get("method") == "tools/call"]


def test_a_step_calls_a_gateway_tool(world: World) -> None:
    world.errand = {"fetch": lookup(), "send": lambda context: context.results["fetch"]["open_deals"] + 1}
    run = carry_out(started_by=PROGRAM)
    assert (run["status"], run["error"]) == ("succeeded", None)
    assert [step["output"] for step in run["steps"][:2]] == [ACME, 4]
    [asked] = gateway_calls(world)
    assert asked["body"]["params"]["name"] == "crm_lookup"
    assert asked["body"]["params"]["arguments"] == {"customer": "acme"}


def test_a_tool_without_a_structured_result_gives_its_text(world: World) -> None:
    world.errand["fetch"] = lambda context: context.call_tool("crm_note", {"customer": "acme", "text": "called"})
    run = carry_out(started_by=PROGRAM)
    assert run["steps"][0]["output"] == "noted for acme"


def test_the_gateway_is_shown_the_key_of_the_program_that_the_run_runs_as(world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    monkeypatch.setenv("API_GATEWAY_KEYS", "evals:mcpk_evals, other:mcpk_other")
    world.errand["fetch"] = lookup()
    for name in ("evals", "other"):
        world.gateway_requests.clear()
        run = carry_out(started_by=StartedBy("api_key", name))
        assert run["status"] == "succeeded"
        # The handshake and the goodbye too.
        assert len(world.gateway_requests) > 1
        assert {request["headers"]["authorization"] for request in world.gateway_requests} == {f"Bearer mcpk_{name}"}
        assert "mcpk_" not in json.dumps(db.get_run(run["id"], spans=True))


def test_every_request_of_a_call_carries_the_id_of_its_span(world: World) -> None:
    async def twice(context: StepContext) -> list[Any]:
        return [await context.call_tool("crm_lookup", {"customer": name}) for name in ("acme", "zenith")]

    world.errand["fetch"] = twice
    run = carry_out(started_by=PROGRAM)
    first, second = spans(run)
    assert first["id"] != second["id"]
    for span, asked in zip((first, second), gateway_calls(world), strict=True):
        session = [request for request in world.gateway_requests if request["headers"]["x-request-id"] == span["id"]]
        assert {request["method"] for request in session} == {"POST", "GET", "DELETE"}  # handshake to goodbye
        assert asked in session
        traceparent = f"00-{run['id'].replace('-', '')}-{span['id'].replace('-', '')[:16]}-01"
        assert asked["body"]["params"]["_meta"]["traceparent"] == traceparent
        assert span["attrs"] == {
            "gatewayCredential": "service-key",
            "requestId": span["id"],
            "traceparent": traceparent,
        }
    assert len(world.gateway_requests) == 2 * len(session)  # nothing went out without an id


def test_a_steps_model_and_tool_calls_are_recorded_with_the_attempt(world: World) -> None:
    hi = [{"role": "user", "content": "hi"}]
    world.model = lambda messages: f"You said {messages[-1]['content']}"

    async def fetch(context: StepContext) -> str:
        await complete(hi)
        await context.call_tool("crm_lookup", {"customer": "acme"})
        if context.attempt == 1:
            raise ConnectionError("again")
        return (await complete(hi, "another-model")).text

    world.errand["fetch"] = fetch
    run = carry_out(started_by=PROGRAM)
    assert attempts(run)[:2] == [("fetch", 1, "failed"), ("fetch", 2, "succeeded")]
    first, second = spans(run, 0), spans(run, 1)
    assert [(span["kind"], span["name"], span["status"]) for span in first] == [
        ("model", "a-model", "ok"),
        ("tool", "crm_lookup", "ok"),
    ]
    assert [(span["kind"], span["name"]) for span in second] == [
        ("model", "a-model"),
        ("tool", "crm_lookup"),
        ("model", "another-model"),
    ]
    assert spans(run, 2) == []  # of a step that called nothing

    model, tool = first
    assert model["input"] == {"messages": hi}
    assert model["output"] == {"role": "assistant", "content": "You said hi"}
    assert model["attrs"] == {"inputTokens": 10, "outputTokens": 2, "finishReason": "stop"}
    assert (tool["input"], tool["output"]["structuredContent"]) == ({"customer": "acme"}, ACME)
    assert tool["output"]["isError"] is False
    assert all(span["error"] is None and span["startedAt"] <= span["endedAt"] for span in first)
    assert "spans" not in db.get_run(run["id"])["steps"][0]


def test_calls_made_at_once_are_each_recorded(world: World) -> None:
    names = ["acme", "zenith", "initech"]

    async def fetch(context: StepContext) -> list[Any]:
        return await asyncio.gather(*(context.call_tool("crm_lookup", {"customer": name}) for name in names))

    world.errand["fetch"] = fetch
    run = carry_out(started_by=PROGRAM)
    assert [found["customer"] for found in run["steps"][0]["output"]] == names
    assert sorted(span["input"]["customer"] for span in spans(run)) == sorted(names)
    assert len({span["id"] for span in spans(run)}) == 3


def test_a_tool_that_fails_is_the_steps_to_handle(world: World) -> None:
    async def fetch(context: StepContext) -> dict[str, Any]:
        found = {}
        for name in ("acme", "nobody"):
            try:
                found[name] = await context.call_tool("crm_lookup", {"customer": name})
            except ToolError as error:
                found[name] = f"skipped: {error}"
        return found

    world.errand["fetch"] = fetch
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "succeeded"
    assert run["steps"][0]["output"] == {
        "acme": ACME,
        "nobody": "skipped: Error executing tool crm_lookup: no such customer",
    }
    ok, failed = spans(run)
    assert (ok["status"], failed["status"]) == ("ok", "error")
    assert failed["error"] == "ToolError: Error executing tool crm_lookup: no such customer"
    assert failed["output"]["isError"] is True


def test_a_tool_error_that_the_step_leaves_alone_fails_the_attempt(world: World) -> None:
    world.errand["fetch"] = lookup("nobody")
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "failed"
    assert run["error"] == "fetch: ToolError: Error executing tool crm_lookup: no such customer"
    assert attempts(run) == [("fetch", number, "failed") for number in (1, 2, 3)]


def test_a_tool_that_the_identity_is_not_offered_ends_the_step_at_once(world: World) -> None:
    """The proposal: such a call ends the step with a message that says so, as another attempt is refused too."""
    world.errand["fetch"] = lambda context: context.call_tool("crm_delete_everything")
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "failed"
    assert run["error"] == (
        "fetch: GiveUp: The run's identity is not granted the tool crm_delete_everything: the gateway does not offer it"
    )
    assert attempts(run) == [("fetch", 1, "failed")]
    assert gateway_calls(world) == []  # the call itself is never sent
    [span] = spans(run)
    assert (span["status"], span["input"]) == ("error", {})
    assert span["error"].startswith("NotGranted: The run's identity is not granted the tool crm_delete_everything")


def test_a_refused_call_in_a_task_group_ends_the_step_at_once(world: World) -> None:
    """A TaskGroup raises what its tasks raise as a group: a refusal in it still isn't tried again."""

    async def fetch(context: StepContext) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(context.call_tool("crm_delete_everything"))

    world.errand["fetch"] = fetch
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "failed"
    assert "GiveUp: The run's identity is not granted the tool crm_delete_everything" in run["error"]
    assert attempts(run) == [("fetch", 1, "failed")]


def test_every_call_of_a_step_carries_its_idempotency_key(world: World) -> None:
    """The same key in every attempt at the step, so that a connector does not repeat a write it has done; another
    step's differs."""

    async def fetch(context: StepContext) -> Any:
        found = await context.call_tool("crm_lookup", {"customer": "acme"})
        if context.attempt == 1:
            raise ConnectionError("again")
        return found

    world.errand |= {"fetch": fetch, "send": lookup("zenith")}
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "succeeded"
    first, second, send = [call["body"]["params"]["_meta"]["idempotencyKey"] for call in gateway_calls(world)]
    assert first == second
    assert send not in (first, "")


def test_each_item_of_a_step_sends_its_own_idempotency_key(world: World) -> None:
    """A connector does not write again for a key it has written for: two items' writes in one step must not share one,
    and an item tried again must send the key it was first sent with."""

    async def fetch(context: StepContext) -> Any:
        async def look_up(customer: str) -> Any:
            found = await context.call_tool("crm_lookup", {"customer": customer})
            if customer == "zenith" and context.attempt == 1:
                raise ConnectionError("again")
            return found

        found = [await context.once(name, lambda name=name: look_up(name)) for name in ("acme", "zenith")]
        return found + [await context.call_tool("crm_lookup", {"customer": "initech"})]

    world.errand["fetch"] = fetch
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "succeeded"
    sent = [
        (call["body"]["params"]["arguments"]["customer"], call["body"]["params"]["_meta"]["idempotencyKey"])
        for call in gateway_calls(world)
    ]
    assert [customer for customer, _ in sent] == ["acme", "zenith", "zenith", "initech"]  # acme was kept
    (_, acme), (_, zenith), (_, again), (_, step) = sent
    assert zenith == again
    assert len({acme, zenith, step}) == 3


@pytest.mark.parametrize(
    ("started_by", "gateway_keys", "error"),
    [
        (PROGRAM, "", 'The API key "evals" has no data access configured (API_GATEWAY_KEYS).'),
        (PROGRAM, "other:mcpk_other", 'The API key "evals" has no data access configured (API_GATEWAY_KEYS).'),
        (ROOT, "evals:mcpk_evals", "A workflow run that runs as a person has no credential for the MCP gateway"),
        # A person by the name of an API key gets no key by it.
        (StartedBy("person", "evals", "id-of-evals"), "evals:mcpk_evals", "A workflow run that runs as a person"),
    ],
)
def test_a_run_without_a_gateway_credential_is_told_so_and_gets_no_other(
    world: World, monkeypatch: Any, started_by: StartedBy, gateway_keys: str, error: str
) -> None:
    monkeypatch.setenv("API_GATEWAY_KEYS", gateway_keys)
    world.errand["fetch"] = lookup()
    run = carry_out(started_by=started_by)
    assert run["status"] == "failed"
    assert run["error"].startswith(f"fetch: GiveUp: {error}")
    assert attempts(run) == [("fetch", 1, "failed")]  # another attempt would find none either
    assert world.gateway_requests == []  # not an agent's key, nor another program's
    assert spans(run) == []


@pytest.mark.parametrize(("status", "tries"), [(401, 3), (403, 1), (500, 3)])
def test_a_gateway_refusal_says_its_status_and_not_the_key(world: World, status: int, tries: int) -> None:
    world.gateway_status = status
    world.errand["fetch"] = lookup()
    run = carry_out(started_by=PROGRAM)
    assert run["status"] == "failed"
    assert f"MCP gateway: HTTP {status}: who are you? Bearer [credential]" in run["error"]
    assert ("The platform's credential for the run's identity was not accepted" in run["error"]) == (status == 401)
    # A 403 refuses the run's identity, which another attempt can't change; the rest may be over by the next one.
    assert ("GiveUp: The run's identity is not granted the tool crm_lookup" in run["error"]) == (status == 403)
    assert len(run["steps"]) == tries
    [span] = spans(run)
    assert (span["status"], span["output"]) == ("error", None)
    assert span["error"].split(": ", 1)[1] in run["error"]
    assert "mcpk_evals" not in json.dumps(db.get_run(run["id"], spans=True))


def test_a_failed_model_call_is_recorded(world: World) -> None:
    async def fetch(context: StepContext) -> str:
        try:
            await complete([{"role": "user", "content": "hi"}])
        except openai.BadRequestError:
            return "refused"
        return "answered"

    world.model = lambda messages: Response("broken", 400)
    world.errand["fetch"] = fetch
    run = carry_out()
    assert run["steps"][0]["output"] == "refused"
    [span] = spans(run)
    assert (span["kind"], span["status"], span["output"]) == ("model", "error", None)
    assert span["error"].startswith("BadRequestError: ")
    assert "model-key" not in json.dumps(span)


def test_a_call_that_the_time_limit_cuts_is_recorded(world: World) -> None:
    world.model = lambda messages: asyncio.sleep(60)
    world.errand["send"] = say_hi
    run = carry_out()
    assert run["error"] == "send: timed out after 0.3 s"
    for attempt in (1, 2):
        [span] = spans(run, attempt)
        assert (span["status"], span["error"]) == (
            "error",
            "cancelled: the step ran out of time, or the server was stopping",
        )
        assert span["endedAt"] is not None


def test_a_call_that_a_restart_cuts_is_recorded(world: World) -> None:
    world.model = lambda messages: asyncio.sleep(60)
    world.errand["send"] = say_hi

    async def stopped_during_the_call() -> str:
        run, _ = workflows.start("errand", {}, ROOT, "manual")
        await _until(lambda: world.model_requests)
        return run["id"]  # asyncio.run cancels what is still going on, as the server does when it stops

    id = asyncio.run(stopped_during_the_call())
    # As a server that was stopped leaves the span, and then as one that was killed does: still open.
    [stopped] = spans({"id": id}, 1)
    assert stopped["error"] == "cancelled: the step ran out of time, or the server was stopping"
    db._run("UPDATE step_spans SET status = 'running', error = NULL, ended_at = NULL WHERE id = ?", stopped["id"])

    world.model = lambda messages: "Hello."
    run = restart(id)
    assert attempts(run)[1:3] == [("send", 1, "interrupted"), ("send", 2, "succeeded")]
    [killed], [again] = spans(run, 1), spans(run, 2)
    assert (killed["status"], killed["error"]) == ("error", "the server restarted during this step")
    assert (again["status"], again["output"]["content"]) == ("ok", "Hello.")


def test_a_model_call_outside_a_step_is_recorded_nowhere(world: World) -> None:
    world.model = lambda messages: "Hello."
    assert asyncio.run(complete([{"role": "user", "content": "hi"}])).text == "Hello."
    assert db._run("SELECT COUNT(*) AS spans FROM step_spans") == [{"spans": 0}]


def test_a_tool_is_called_from_a_step_that_the_runner_runs(world: World) -> None:
    context = StepContext("a-run", RunsAs("api_key", "evals"), {}, {}, "a-run:fetch", 1)
    with pytest.raises(RuntimeError, match="while the workflow runner runs it"):
        asyncio.run(context.call_tool("crm_lookup", {"customer": "acme"}))
    assert world.gateway_requests == []


def test_a_runs_trace_is_read_by_admins_and_not_by_programs(
    visitor: httpx.Client, world: World, monkeypatch: Any
) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    world.errand["fetch"] = lookup()
    id = visitor.post(START, json={}, headers=KEY).json()["runId"]
    wait_for(lambda: over(id))

    plain = visitor.get(f"/api/runs/{id}", headers=KEY).json()
    assert plain["status"] == "succeeded" and all("spans" not in step for step in plain["steps"])
    assert plain["steps"][0]["output"] == ACME
    # The spans hold the prompts and the tools' raw results: not for a program, its own run or not.
    for key in (KEY, {"authorization": "Bearer key-2"}):
        refused = visitor.get(f"/api/runs/{id}?trace=true", headers=key)
        assert refused.status_code == 403
        assert "without its trace" in refused.json()["detail"]
    assert visitor.get(f"/api/runs/{id}?trace=true").status_code == 401

    traced = sign_in(visitor, "root@example.com").get(f"/api/runs/{id}?trace=true")
    assert traced.status_code == 200
    fetch, send, report = traced.json()["steps"]
    assert [(span["kind"], span["name"], span["output"]["structuredContent"]) for span in fetch["spans"]] == [
        ("tool", "crm_lookup", ACME)
    ]
    assert send["spans"] == report["spans"] == []
    without = {name: value for name, value in fetch.items() if name != "spans"}
    assert without == plain["steps"][0]


def test_deleting_a_run_deletes_its_spans(world: World) -> None:
    world.errand["fetch"] = lookup()
    run = carry_out(started_by=PROGRAM)
    assert db._run("SELECT COUNT(*) AS spans FROM step_spans") == [{"spans": 1}]
    db.delete_run(run["id"])
    assert db._run("SELECT COUNT(*) AS spans FROM step_spans") == [{"spans": 0}]
