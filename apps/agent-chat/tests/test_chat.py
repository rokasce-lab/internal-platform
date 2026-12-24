import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import Response
from standins import World, call

from agent_chat.core import db
from agent_chat.core.messages import for_model
from agent_chat.core.tracer import Tracer, error_text
from agent_chat.gateways.mcp import _say_status
from agent_chat.run import manifests, runs
from agent_chat.run.agents import answer_text


def question(text: str, id: str = "c1") -> dict[str, Any]:
    return {"id": id, "message": {"id": f"id of {text}", "role": "user", "parts": [{"type": "text", "text": text}]}}


def ask(client: httpx.Client, text: str, id: str = "c1") -> list[dict[str, Any]]:
    """The chunks the page gets."""
    answer = client.post("/api/chat", json=question(text, id))
    assert answer.status_code == 200, answer.text
    assert answer.headers["x-vercel-ai-ui-message-stream"] == "v1"
    events = [line.removeprefix("data: ") for line in answer.text.split("\n\n") if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    return [json.loads(event) for event in events[:-1]]


def tree(turn: dict[str, Any], parent: str | None = None) -> list[Any]:
    spans = [span for span in turn["spans"] if span["parentId"] == parent]
    return [(span["kind"], span["name"], span["status"], tree(turn, span["id"])) for span in spans]


def wait_for(done: Callable[[], Any]) -> Any:
    for _ in range(100):
        if found := done():
            return found
        time.sleep(0.05)
    raise AssertionError("it never happened")


MODEL = ("model", "a-model", "ok", [])


def test_a_question_goes_through_an_agent_and_the_gateway(ana: httpx.Client, world: World) -> None:
    chunks = ask(ana, "What was revenue?")

    kinds = [chunk["type"] for chunk in chunks if not chunk.get("preliminary")]
    assert [kind for i, kind in enumerate(kinds) if kinds[i - 1] != kind] == [
        *("start", "start-step", "tool-input-start", "tool-input-available", "tool-output-available", "finish-step"),
        *("start-step", "text-start", "text-delta", "text-end", "finish-step", "finish"),
    ]
    assert any(chunk.get("preliminary") for chunk in chunks)  # the card fills in while the agent works

    # What is stored is what was streamed.
    asked, answer = ana.get("/api/conversations/c1").json()["messages"]
    assert asked == question("What was revenue?")["message"]
    assert answer["id"] == chunks[0]["messageId"]
    _, card, _, text = answer["parts"]
    assert text == {"type": "text", "text": "In short, I ran it: revenue: 42  ", "state": "done"}
    assert (card["type"], card["state"], card["input"]) == (
        "tool-finance",
        "output-available",
        {"task": "Revenue in 2026?"},
    )
    run = card["output"]
    assert (run["status"], run["label"], run["toolCalls"], run["text"]) == (
        "done",
        "Finance agent",
        1,
        "I ran it: revenue: 42 ",
    )
    query = run["message"]["parts"][1]
    assert (query["type"], query["toolName"], query["input"]) == (
        "dynamic-tool",
        "bq-finance_run_query",
        {"sql": "SELECT 1"},
    )
    assert query["output"]["content"][0]["text"] == "revenue: 42"

    # Only the agent's own tools are offered to it, and only its key goes to the gateway.
    offered = [[tool["function"]["name"] for tool in request["tools"]] for request in world.model_requests]
    assert offered == [["finance", "nordsec_base"], *[["bq-finance_run_query"]] * 2, ["finance", "nordsec_base"]]
    assert world.model_requests[0]["headers"]["authorization"] == "Bearer model-key"

    trace = ana.get("/api/conversations/c1/trace").json()
    [turn] = trace["turns"]
    assert (turn["id"], turn["status"], turn["source"]) == (answer["metadata"]["turnId"], "ok", "ui")
    query_span = ("tool", "bq-finance_run_query", "ok", [])
    agent_span = ("agent", "finance", "ok", [MODEL, query_span, MODEL])
    assert tree(turn) == [("agent", "orchestrator", "ok", [MODEL, ("tool", "finance", "ok", [agent_span]), MODEL])]
    assert turn["spans"][0]["attrs"]["inputTokens"] == 20
    assert [span["input"] for span in turn["spans"] if span["name"] == "bq-finance_run_query"] == [{"sql": "SELECT 1"}]
    assert all(span["endedAt"] for span in turn["spans"])


def assert_joined(turn: dict[str, Any], span: dict[str, Any], request: dict[str, Any]) -> None:
    """The gateway got the span's id, and the trace says so."""
    traceparent = f"00-{turn['id'].replace('-', '')}-{span['id'].replace('-', '')[:16]}-01"
    assert request["headers"]["x-request-id"] == span["id"] == span["attrs"]["requestId"]
    assert request["body"]["params"]["_meta"]["traceparent"] == traceparent == span["attrs"]["traceparent"]


def test_gateway_calls_carry_the_id_of_their_span(ana: httpx.Client, world: World) -> None:
    usual = world.model
    queries = ["SELECT 1", "SELECT missing", "SELECT 3"]  # the second one fails
    world.model = lambda messages: (
        [call("bq-finance_run_query", sql=sql) for sql in queries]
        if "finance domain agent" in messages[0]["content"] and messages[-1]["role"] == "user"
        else usual(messages)
    )
    ask(ana, "What was revenue?")

    [turn] = ana.get("/api/conversations/c1/trace").json()["turns"]
    spans = {span["input"]["sql"]: span for span in turn["spans"] if span["name"] == "bq-finance_run_query"}
    calls = [request for request in world.gateway_requests if request["body"].get("method") == "tools/call"]
    assert sorted(request["body"]["params"]["arguments"]["sql"] for request in calls) == sorted(queries)
    assert len({span["id"] for span in spans.values()}) == 3
    for request in calls:
        assert_joined(turn, spans[request["body"]["params"]["arguments"]["sql"]], request)

    # Everything else on the connection is the agent's.
    [agent] = [span for span in turn["spans"] if (span["kind"], span["name"]) == ("agent", "finance")]
    others = [request for request in world.gateway_requests if request not in calls]
    assert {"initialize", "tools/list"} <= {request["body"].get("method") for request in others}
    assert "DELETE" in {request["method"] for request in others}
    assert {request["headers"]["x-request-id"] for request in others} == {agent["id"]}
    for request in others:
        if request["body"].get("method") == "tools/list":
            assert_joined(turn, agent, request)


def test_a_refused_gateway_call_still_records_its_id(ana: httpx.Client, world: World) -> None:
    world.gateway_status = 503
    ask(ana, "What was revenue?")
    [turn] = ana.get("/api/conversations/c1/trace").json()["turns"]
    [agent] = [span for span in turn["spans"] if (span["kind"], span["name"]) == ("agent", "finance")]
    assert agent["status"] == "error"
    assert world.gateway_requests
    assert {request["headers"]["x-request-id"] for request in world.gateway_requests} == {agent["attrs"]["requestId"]}


def test_the_next_question_carries_the_conversation(ana: httpx.Client, world: World) -> None:
    ask(ana, "What was revenue?")
    world.model_requests.clear()
    world.model = lambda messages: "Hello."
    ask(ana, "Thanks")

    _, *history = world.model_requests[0]["messages"]
    assert [message["role"] for message in history] == ["user", "assistant", "tool", "assistant", "user"]
    assert history[1]["tool_calls"][0]["function"] == {"name": "finance", "arguments": '{"task": "Revenue in 2026?"}'}
    assert history[2]["content"] == "I ran it: revenue: 42 "
    assert history[4]["content"] == "Thanks"


def test_agents_of_one_step_run_together_and_one_may_fail(ana: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("MCP_KEY_NORDSEC_BASE", "")
    usual = world.model
    world.model = lambda messages: (
        [call("finance", task="a"), call("nordsec_base", task="b"), call("finance"), call("nobody", task="c")]
        if "You are the orchestrator" in messages[0]["content"] and messages[-1]["role"] == "user"
        else usual(messages)
    )
    ask(ana, "Everything?")

    parts = db.get_conversation("c1")["messages"][-1]["parts"]
    cards = [(part["type"], part["state"]) for part in parts if part["type"].startswith("tool-")]
    failed = "output-error"
    assert cards == [
        ("tool-finance", "output-available"),
        ("tool-nordsec_base", failed),
        ("tool-finance", failed),
        ("tool-nobody", failed),
    ]
    told = [m["content"] for m in world.model_requests[-1]["messages"] if m["role"] == "tool"]
    assert told[0] == "I ran it: revenue: 42 "
    assert "No MCP gateway service account is configured for the Nordsec base data agent." in told[1]
    assert '"task" is required' in told[2]
    assert "There is no tool nobody" in told[3]


def test_malformed_arguments_are_told_to_the_model(ana: httpx.Client, world: World) -> None:
    broken = [{"name": "finance", "arguments": '{"task": '}, {"name": "finance", "arguments": "[1]"}]
    world.model = lambda messages: "Sorry." if messages[-1]["role"] == "tool" else broken
    assert ask(ana, "Revenue?")[-1]["type"] == "finish"
    told = [message["content"] for message in world.model_requests[-1]["messages"] if message["role"] == "tool"]
    assert told == ["ValueError: The arguments must be a JSON object."] * 2


def test_a_failing_gateway_tool_is_told_to_the_agent(ana: httpx.Client, world: World) -> None:
    usual = world.model
    world.model = lambda messages: (
        [call("bq-finance_run_query", sql="SELECT missing")]
        if "finance domain agent" in messages[0]["content"] and messages[-1]["role"] == "user"
        else usual(messages)
    )
    chunks = ask(ana, "What was revenue?")
    assert "no such table" in world.model_requests[2]["messages"][-1]["content"]
    assert chunks[-1]["type"] == "finish"


def test_a_gateway_that_is_down_fails_only_the_agent(ana: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://127.0.0.1:9/mcp")
    chunks = ask(ana, "What was revenue?")
    [failed] = [chunk for chunk in chunks if chunk["type"] == "tool-output-error"]
    assert "ConnectError" in failed["errorText"]
    assert chunks[-1]["type"] == "finish"


def test_a_model_error_is_shown_short_and_recorded(ana: httpx.Client, world: World) -> None:
    page = "<!DOCTYPE html><html><title>Blocked</title><h1>Sorry</h1>Ray ID: <b>ab12</b></html>"
    world.model = lambda messages: Response(page, 403, media_type="text/html")
    error = ask(ana, "Hi")[-1]
    assert error["type"] == "error"
    assert "[HTML page: Blocked · Sorry · Cloudflare Ray ID ab12]" in error["errorText"]

    [turn] = ana.get("/api/conversations/c1/trace").json()["turns"]
    assert (turn["status"], turn["error"]) == ("error", error["errorText"])
    assert tree(turn) == [("agent", "orchestrator", "error", [("model", "a-model", "error", [])])]


def test_an_agent_stops_at_its_step_limit(ana: httpx.Client, world: World) -> None:
    world.model = lambda messages: (
        [call("finance", task="again")] if "You are the orchestrator" in messages[0]["content"] else "Done."
    )
    assert ask(ana, "Loop")[-1]["type"] == "finish"
    assert sum("You are the orchestrator" in request["messages"][0]["content"] for request in world.model_requests) == 6


def slow_finance(world: World) -> None:
    """The finance agent writes for a few seconds."""
    usual = world.model
    world.model = lambda messages: "word " * 300 if messages[-1]["content"] == "revenue: 42" else usual(messages)
    world.delay = 0.02


def watch_until(client: httpx.Client, text: str, method: str, path: str, **request: Any) -> str:
    """Reads a stream until it has the text, then hangs up."""
    with client.stream(method, path, **request) as answer:
        seen = ""
        for piece in answer.iter_text():
            seen += piece
            if text in seen:
                return seen
    raise AssertionError(f"never saw {text}")


def ended(id: str = "c1") -> dict[str, Any]:
    """The conversation's last turn, once it is over."""
    return wait_for(lambda: (turn := db.list_turns(id)[-1])["status"] != "running" and turn)


def test_a_cut_connection_does_not_stop_the_turn(ana: httpx.Client, world: World) -> None:
    usual = world.model
    world.model = lambda messages: "word " * 50 if messages[-1]["content"] == "revenue: 42" else usual(messages)
    world.delay = 0.02
    before = watch_until(ana, "word word", "POST", "/api/chat", json=question("Revenue?"))
    assert ana.get("/api/conversations/c1").json()["running"] is True
    assert ana.post("/api/chat", json=question("Me too")).status_code == 409

    again = ana.get("/api/chat/c1/stream")
    assert again.headers["x-vercel-ai-ui-message-stream"] == "v1"
    chunks = [json.loads(line[6:]) for line in again.text.split("\n\n") if line.startswith("data: {")]
    assert json.dumps(chunks[0]) in before  # a replay from the start, of the same message
    assert chunks[-1]["type"] == "finish"
    assert "".join(chunk.get("delta", "") for chunk in chunks).startswith("In short")
    assert ended()["status"] == "ok"
    assert ana.get("/api/conversations/c1").json()["running"] is False
    # Finished, it can still be watched (the connection may be cut on the last chunk), with one output per agent.
    outputs = [line for line in ana.get("/api/chat/c1/stream").text.split("\n\n") if "tool-output-available" in line]
    assert len(outputs) == 1
    assert "preliminary" not in outputs[0].partition('"message"')[0]


def test_stop_ends_the_work_and_keeps_what_was_shown(ana: httpx.Client, world: World) -> None:
    """Stopped while the finance agent is writing, its gateway connection open."""
    slow_finance(world)
    watch_until(ana, "word word", "POST", "/api/chat", json=question("Revenue?"))
    assert ana.post("/api/chat/c1/stop").status_code == 204

    turn = ended()
    assert (turn["status"], turn["error"]) == ("error", "stopped by the user")
    assert "running" not in {span["status"] for span in turn["spans"]}
    assert len(world.model_requests) == 3  # the orchestrator was not asked again
    assert '"type": "abort"' in ana.get("/api/chat/c1/stream").text
    _, partial = db.get_conversation("c1")["messages"]
    assert "word word" in partial["parts"][1]["output"]["message"]["parts"][-1]["text"]

    world.model, world.delay = lambda messages: "Fine.", 0
    assert ask(ana, "Go on")[-1]["type"] == "finish"
    assert ana.post("/api/chat/c1/stop").status_code == 204  # nothing to stop


def test_a_stopped_turn_does_not_erase_the_next_question(ana: httpx.Client, world: World) -> None:
    slow_finance(world)
    world.gateway_goodbye = 1.0  # the stopped turn is still leaving the gateway
    watch_until(ana, "word word", "POST", "/api/chat", json=question("First?"))
    ana.post("/api/chat/c1/stop")
    world.model, world.delay = lambda messages: "Second answer.", 0
    ask(ana, "Second?")
    wait_for(lambda: all(turn["status"] != "running" for turn in db.list_turns("c1")))
    time.sleep(0.1)

    messages = db.get_conversation("c1")["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"] * 2
    assert messages[2]["id"] == "id of Second?"
    assert messages[3]["parts"][1]["text"] == "Second answer. "


def test_only_who_sees_the_conversation_can_watch_or_stop(ana: httpx.Client) -> None:
    db.create_conversation("bos", "bo@example.com", "Bo's")
    db.create_conversation("anas", "ana@example.com", "Ana's")
    for id, status in (("bos", 404), ("none", 404), ("anas", 204)):
        assert ana.get(f"/api/chat/{id}/stream").status_code == status
        assert ana.post(f"/api/chat/{id}/stop").status_code == status
    ana.cookies.clear()
    assert ana.get("/api/chat/anas/stream").status_code == 401


def test_turns_that_died_with_the_server_are_marked(world: World, tmp_path: Any) -> None:
    db.create_conversation("c1", "ana@example.com", "Q")
    db.insert_turn("t1", "c1", "ana@example.com", "ui", "Q")
    db.insert_span("s1", "t1", None, "agent", "orchestrator", None, {})
    db._open.cache_clear()  # a new process
    [turn] = db.list_turns("c1")
    assert (turn["status"], turn["error"]) == ("error", "the server restarted during this turn")
    assert turn["endedAt"]
    assert turn["spans"][0]["status"] == "error"


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_gateway_refusal_says_its_status(ana: httpx.Client, world: World, status: int) -> None:
    world.gateway_status = status
    [failed] = [chunk for chunk in ask(ana, "Revenue?") if chunk["type"] == "tool-output-error"]
    assert f"MCP gateway: HTTP {status}: who are you? Bearer [credential]" in failed["errorText"]
    assert "mcpk_finance" not in json.dumps(ana.get("/api/conversations/c1/trace").json())


def test_a_refusal_of_a_request_without_a_credential_says_its_status(world: World) -> None:
    async def scenario() -> None:
        check = _say_status(manifests.agents()[0].label, None)
        refusal = httpx2.MockTransport(lambda request: httpx2.Response(401, text="sign in first"))
        async with httpx2.AsyncClient(transport=refusal, event_hooks={"response": [check]}) as client:
            await client.get("http://gateway.test/mcp")

    with pytest.raises(RuntimeError, match="MCP gateway: HTTP 401: sign in first$"):
        asyncio.run(scenario())


@pytest.mark.parametrize(
    "last",
    [
        {"choices": [], "usage": {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}},
        {"choices": [{"index": 0, "delta": None, "finish_reason": "stop"}]},
    ],
)
def test_odd_last_chunks_do_not_fail_the_answer(ana: httpx.Client, world: World, last: dict[str, Any]) -> None:
    world.model, world.last_chunk = lambda messages: "Fine.", last
    assert ask(ana, "Hi")[-1]["type"] == "finish"


def test_half_an_emoji_does_no_harm(ana: httpx.Client, world: World) -> None:
    world.model = lambda messages: "\ud83d"
    chunks = ask(ana, "Hi")
    assert chunks[-1]["type"] == "finish"
    db._run("UPDATE conversations SET messages = ?", json.dumps([question("\ude00")["message"]]))  # as stored before
    assert ana.get("/api/conversations/c1").status_code == 200
    assert ask(ana, "Again")[-1]["type"] == "finish"
    raw = json.dumps({"message": "half \ud83d"})
    assert "answer" in ana.post("/api/agent", content=raw, headers=KEY).json()


def test_silence_is_filled(ana: httpx.Client, world: World) -> None:
    world.model, world.delay = lambda messages: "Slow.", 0.7
    assert ana.post("/api/chat", json=question("Hi")).text.count(": keep-alive\n\n") >= 2


def test_bad_questions(ana: httpx.Client) -> None:
    assert ana.post("/api/chat", json=question("  ")).status_code == 400
    assistant = question("hi")
    assistant["message"]["role"] = "assistant"
    for bad in ({}, {"id": "", "message": question("hi")["message"]}, assistant):
        assert ana.post("/api/chat", json=bad).status_code == 422
    assert ana.get("/api/conversations").json()["conversations"] == []


def test_conversations_of_the_typescript_server_still_read() -> None:
    run = {"agent": "finance", "label": "Finance agent", "status": "running", "toolCalls": 0, "durationMs": 1}
    stored = [
        {"id": "1", "role": "user", "parts": [{"type": "text", "text": "Q"}]},
        {"id": "", "role": "assistant", "metadata": {"turnId": "t"}, "parts": [
            {"type": "step-start"},
            {"type": "reasoning", "text": "hm", "state": "done"},
            {"type": "tool-finance", "toolCallId": "a", "state": "output-available", "input": {"task": "T"}, "output": run | {"text": "42"}},
            {"type": "tool-finance", "toolCallId": "b", "state": "output-available", "input": {"task": "U"}, "output": run, "preliminary": True},
            {"type": "tool-finance", "toolCallId": "c", "state": "output-error", "input": {"task": "V"}, "errorText": "no"},
            {"type": "tool-finance", "toolCallId": "d", "state": "input-streaming"},
            {"type": "step-start"},
            {"type": "text", "text": "It is 42.", "state": "done"},
        ]},
    ]  # fmt: skip
    user, asked, *results, answer = for_model(stored, answer_text)
    assert user == {"role": "user", "content": "Q"}
    assert [made["id"] for made in asked["tool_calls"]] == ["a", "c"]  # b was stopped, d never finished
    assert [(result["tool_call_id"], result["content"]) for result in results] == [("a", "42"), ("c", "no")]
    assert answer == {"role": "assistant", "content": "It is 42."}
    assert answer_text(run) == "Finance agent returned no answer."


def test_error_text_looks_inside_groups() -> None:
    assert error_text(ExceptionGroup("x", [ExceptionGroup("y", [ValueError("no")])])) == "ValueError: no"


KEY = {"authorization": "Bearer key-1", "sec-fetch-site": ""}


def test_the_tool_api(visitor: httpx.Client, world: World) -> None:
    answer = visitor.post("/api/agent", json={"message": " Revenue? "}, headers=KEY).json()
    id = answer["conversationId"]
    [turn] = db.list_turns(id)
    assert answer == {
        "status": "done",
        "runId": turn["id"],
        "answer": "In short, I ran it: revenue: 42  ",
        "conversationId": id,
        "traceUrl": f"https://platform.test/debug/{id}#turn-{turn['id']}",
    }
    assert (turn["source"], turn["question"]) == ("api", "Revenue?")

    world.model = lambda messages: "Yes."
    visitor.post("/api/agent", json={"message": "Sure?", "conversationId": id}, headers=KEY)
    assert [m["role"] for m in world.model_requests[-1]["messages"]] == ["system", "user", "assistant", "user"]

    world.model = lambda messages: Response("broken", 400)
    failed = visitor.post("/api/agent", json={"message": "And now?", "conversationId": id}, headers=KEY)
    assert failed.status_code == 200
    assert failed.json()["status"] == "error"
    assert "BadRequestError" in failed.json()["error"]


def test_a_long_tool_api_run_is_polled(visitor: httpx.Client, world: World, monkeypatch: Any) -> None:
    world.model, world.delay = lambda messages: "Slow, but here.", 0.5
    started = visitor.post("/api/agent", json={"message": "Long?"}, headers=KEY)
    run = started.json()
    assert (started.status_code, run["status"]) == (202, "running")
    assert run["pollUrl"] == f"https://platform.test/api/agent/runs/{run['runId']}"

    path = f"/api/agent/runs/{run['runId']}"
    assert visitor.get(path, headers=KEY).status_code == 202
    done = wait_for(lambda: (answer := visitor.get(path, headers=KEY)).status_code == 200 and answer.json())
    assert (done["status"], done["answer"]) == ("done", "Slow, but here. ")
    [_, answer] = db.get_conversation(run["conversationId"])["messages"]
    assert answer["metadata"] == {"turnId": run["runId"]}

    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    assert visitor.get(path, headers={"authorization": "Bearer key-2"}).status_code == 404
    assert visitor.get(path).status_code == 401
    assert visitor.get("/api/agent/runs/none", headers=KEY).status_code == 404


def test_the_tool_api_refuses(ana: httpx.Client) -> None:
    db.create_conversation("anas", "ana@example.com", "Ana's")

    def refusal(headers: dict[str, str], **request: Any) -> tuple[int, str]:
        answer = ana.post("/api/agent", headers=headers, **request)
        return answer.status_code, answer.json()["error"]

    for headers in (
        {},
        {"authorization": "Bearer wrong-key"},
        {"authorization": "key-1"},
        {"authorization": "Basic key-1"},
    ):
        assert refusal(headers, json={"message": "hi"}) == (401, "invalid or missing API key")
    assert refusal(KEY, content="{") == (400, "body must be JSON")
    assert refusal(KEY, json=["message"]) == (400, '"message" is required')
    assert refusal(KEY, json={"message": "hi", "conversationId": "anas"}) == (404, "conversation not found")


def both_agents(world: World) -> None:
    """The orchestrator asks both domain agents, and each runs a query."""

    def model(messages: list[dict[str, Any]]) -> Any:
        if messages[-1]["role"] == "tool":
            return "Done."
        if "You are the orchestrator" in messages[0]["content"]:
            return [call("finance", task="a"), call("nordsec_base", task="b")]
        finance = "finance domain agent" in messages[0]["content"]
        return [call("bq-finance_run_query" if finance else "bq-nordsec-base_run_query", sql="SELECT 1")]

    world.model = model


def credentials(world: World) -> dict[str, set[str]]:
    """What each tool was called with; "" is for the rest of the connections."""
    seen: dict[str, set[str]] = {}
    for request in world.gateway_requests:
        body = request["body"]
        tool = body["params"]["name"] if body.get("method") == "tools/call" else ""
        seen.setdefault(tool, set()).add(request["headers"]["authorization"])
    return seen


def test_people_use_the_agents_gateway_keys(ana: httpx.Client, world: World) -> None:
    both_agents(world)
    ask(ana, "Everything?")
    finance, base = "Bearer mcpk_finance", "Bearer mcpk_base"
    assert credentials(world) == {
        "": {finance, base},
        "bq-finance_run_query": {finance},
        "bq-nordsec-base_run_query": {base},
    }


def test_each_api_key_uses_its_own_gateway_key(visitor: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,Other:key-2")
    monkeypatch.setenv("API_GATEWAY_KEYS", "evals:mcpk_evals, other:mcpk_other")
    both_agents(world)
    for key, gateway_key in (("key-1", "mcpk_evals"), ("key-2", "mcpk_other")):
        world.gateway_requests.clear()
        headers = {"authorization": f"Bearer {key}"}
        answer = visitor.post("/api/agent", json={"message": "Everything?"}, headers=headers).json()
        assert answer["status"] == "done"
        tools = ("", "bq-finance_run_query", "bq-nordsec-base_run_query")
        assert credentials(world) == {tool: {f"Bearer {gateway_key}"} for tool in tools}
        assert "mcpk_" not in json.dumps(db.list_turns(answer["conversationId"]))


@pytest.mark.parametrize("gateway_keys", ["", "evals:", "other:mcpk_other"])
@pytest.mark.parametrize("agent", ["finance", "nordsec_base"])
def test_an_api_key_without_a_gateway_key_has_no_data(
    visitor: httpx.Client, world: World, monkeypatch: Any, gateway_keys: str, agent: str
) -> None:
    monkeypatch.setenv("API_GATEWAY_KEYS", gateway_keys)
    world.model = lambda messages: [call(agent, task="Numbers?")]
    answer = visitor.post("/api/agent", json={"message": "Numbers?"}, headers=KEY)
    assert (answer.status_code, answer.json()["status"]) == (200, "error")
    assert 'The API key "evals" has no data access configured' in answer.json()["error"]
    assert world.gateway_requests == []
    assert len(world.model_requests) == 1  # the orchestrator is not asked again
    [turn] = db.list_turns(answer.json()["conversationId"])
    assert {span["status"] for span in turn["spans"] if span["kind"] != "model"} == {"error"}

    world.model = lambda messages: "Hello."  # what needs no agent still works
    assert visitor.post("/api/agent", json={"message": "Hi"}, headers=KEY).json()["status"] == "done"


def test_the_nexos_hosted_agent(ana: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("NEXOS_APPS_AGENT_ID", "agent-1")
    monkeypatch.setenv("NEXOS_AGENT_API_KEY", "agent-key")
    world.model = lambda messages: "Done." if messages[-1]["role"] == "tool" else [call("apps_data", task="Installs?")]
    ask(ana, "Installs?")

    [asked] = [request for request in world.model_requests if request["model"] == "agent-1"]
    assert asked["messages"] == [{"role": "user", "content": "Installs?"}]
    assert asked["headers"]["x-api-key"] == "agent-key"
    assert "authorization" not in asked["headers"]
    assert world.model_requests[-1]["messages"][-1]["content"] == "7 installs"


def test_the_nexos_hosted_agent_is_not_for_programs(visitor: httpx.Client, world: World, monkeypatch: Any) -> None:
    monkeypatch.setenv("NEXOS_APPS_AGENT_ID", "agent-1")
    monkeypatch.setenv("NEXOS_AGENT_API_KEY", "agent-key")
    world.model = lambda messages: "Done." if messages[-1]["role"] == "tool" else [call("apps_data", task="Installs?")]
    answer = visitor.post("/api/agent", json={"message": "Installs?"}, headers=KEY).json()

    assert answer["status"] == "done"
    assert {request["model"] for request in world.model_requests} == {"a-model"}
    first, last = world.model_requests
    assert [tool["function"]["name"] for tool in first["tools"]] == ["finance", "nordsec_base"]
    assert "apps_data" not in first["messages"][0]["content"]
    assert "There is no tool apps_data" in last["messages"][-1]["content"]


@pytest.mark.parametrize("asker", ["person", "program"])
def test_an_agent_without_gateway_tools_is_not_run(ana: httpx.Client, world: World, asker: str) -> None:
    world.hidden_tools = {"": {"bq-finance_run_query"}}  # from the service accounts, which name nobody
    both_agents(world)
    if asker == "person":
        assert ask(ana, "Everything?")[-1]["type"] == "finish"
    else:
        answer = ana.post("/api/agent", json={"message": "Everything?"}, headers=KEY).json()
        assert answer["status"] == "done"

    assert not any("finance domain agent" in request["messages"][0]["content"] for request in world.model_requests)
    finance, base = [m["content"] for m in world.model_requests[-1]["messages"] if m["role"] == "tool"]
    assert "no access to the Finance agent" in finance
    assert base == "Done. "


def test_deleting_a_conversation_ends_its_turn(ana: httpx.Client, world: World) -> None:
    slow_finance(world)
    watch_until(ana, "word word", "POST", "/api/chat", json=question("Revenue?"))
    run = runs.get("c1")
    assert ana.delete("/api/conversations/c1").status_code == 200
    wait_for(lambda: run.done)
    assert len(world.model_requests) == 3
    assert (db.get_conversation("c1"), db.list_turns("c1")) == (None, [])


def test_a_reload_right_after_stop_still_finds_the_turn(ana: httpx.Client, world: World) -> None:
    """The partial answer is stored only when the turn has left the gateway."""
    slow_finance(world)
    world.gateway_goodbye = 0.5
    watch_until(ana, "word word", "POST", "/api/chat", json=question("Revenue?"))
    ana.post("/api/chat/c1/stop")
    now = ana.get("/api/conversations/c1").json()
    assert (now["running"], len(now["messages"])) == (True, 1)
    ana.get("/api/chat/c1/stream")
    now = ana.get("/api/conversations/c1").json()
    assert (now["running"], len(now["messages"])) == (False, 2)


@pytest.mark.parametrize("end", ["stop", "close"])
def test_a_turn_ended_before_its_first_wait_is_over(world: World, end: str) -> None:
    db.create_conversation("c1", "ana@example.com", "Q")

    async def scenario() -> list[str]:
        run = runs.ChatRun(Tracer("c1", "ana@example.com", "ui", "Q"))

        async def turn() -> None:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError as error:
                run.tracer.finish(None, error)
                raise

        run.start(turn())
        if end == "stop":
            run.stop()
        else:
            await runs.close()
        return [chunk async for chunk in run.watch()]

    assert len(asyncio.run(asyncio.wait_for(scenario(), 5))) == 1
    reasons = {"stop": "stopped by the user", "close": "the server restarted during this turn"}
    assert db.list_turns("c1")[0]["error"] == reasons[end]
