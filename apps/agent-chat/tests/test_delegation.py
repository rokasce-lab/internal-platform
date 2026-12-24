"""The gateway is told who asked: MCP_GATEWAY_CREDENTIAL=person-assertion."""

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import httpx2
import jwt
import pytest
from conftest import sign_in
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, Encoding, NoEncryption, PrivateFormat
from standins import AUDIENCE, World, call
from test_chat import KEY, ask, question

from agent_chat.core import db
from agent_chat.identity import delegation
from agent_chat.identity.oidc import Person

ANA, BO = "id-of-ana@example.com", "id-of-bo@example.com"


def pem(key: Any, encryption: Any = None) -> str:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, encryption or NoEncryption()).decode()


SIGNING_KEY = ec.generate_private_key(ec.SECP256R1())
PEM = pem(SIGNING_KEY)


@pytest.fixture
def delegating(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    for name, value in {
        "MCP_GATEWAY_CREDENTIAL": "person-assertion",
        "MCP_ASSERTION_ISSUER": "ai-platform",
        "MCP_ASSERTION_AUDIENCE": AUDIENCE,
        "MCP_ASSERTION_KEY": PEM,
        "MCP_ASSERTION_KEY_ID": "platform-1",
    }.items():
        monkeypatch.setenv(name, value)
    world.gateway_trusts = SIGNING_KEY.public_key()
    return world


@pytest.fixture
def advance(world: World, monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Moves the platform's and the gateway's clocks."""
    ahead = 0.0

    def clock() -> float:
        return time.time() + ahead

    def move(seconds: float) -> None:
        nonlocal ahead
        ahead += seconds

    monkeypatch.setattr(delegation, "clock", clock)
    world.clock = clock
    return move


def tokens(world: World) -> list[str]:
    """What the gateway got as bearer credentials, each once, in order."""
    return list(
        dict.fromkeys(request["headers"]["authorization"].removeprefix("Bearer ") for request in world.gateway_requests)
    )


def failure(chunks: list[dict[str, Any]]) -> str:
    [failed] = [chunk for chunk in chunks if chunk["type"] == "tool-output-error"]
    return failed["errorText"]


def agent_spans(conversation: str = "c1") -> list[dict[str, Any]]:
    spans = [span for turn in db.list_turns(conversation) for span in turn["spans"]]
    return [span for span in spans if span["kind"] == "agent" and span["name"] != "orchestrator"]


def test_the_gateway_is_told_who_asked(ana: httpx.Client, delegating: World) -> None:
    ask(ana, "What was revenue?")

    [turn] = db.list_turns("c1")
    assert turn["answer"] == "In short, I ran it: revenue: 42  "
    requests = delegating.gateway_requests
    assert {"initialize", "tools/list", "tools/call"} <= {request["body"].get("method") for request in requests}
    [token] = tokens(delegating)  # one is enough for a short run
    assert jwt.get_unverified_header(token) == {"alg": "ES256", "kid": "platform-1", "typ": "JWT"}
    claims = requests[0]["claims"]
    assert claims.pop("exp") - claims["iat"] == 300
    assert abs(claims.pop("iat") - time.time()) < 60
    assert claims.pop("jti")
    assert claims == {
        "iss": "ai-platform",
        "sub": ANA,
        "email": "ana@example.com",
        "aud": AUDIENCE,
        "act": {"client_id": "ai-platform", "sub": "finance"},
        "run_id": turn["id"],
    }
    [agent] = agent_spans()
    assert agent["attrs"]["gatewayCredential"] == "person-assertion"


def test_people_share_neither_session_nor_assertion_nor_tools(
    ana: httpx.Client, delegating: World, addresses: tuple[str, str]
) -> None:
    """Both ask the same agent at the same time; the gateway shows Bo none of its tools."""
    delegating.hidden_tools[BO] = {"bq-finance_run_query"}
    usual = delegating.model

    def model(messages: list[dict[str, Any]]) -> Any:
        if messages[-1]["content"] == "Bo?":
            return [call("finance", task="Revenue for Bo?")]
        return "I have no tools." if messages[-1]["content"] == "Revenue for Bo?" else usual(messages)

    delegating.model = model
    with httpx.Client(base_url=addresses[0], headers={"sec-fetch-site": "same-origin"}, timeout=20) as client:
        bo = sign_in(client, "bo@example.com")
        with ThreadPoolExecutor() as pool:
            list(pool.map(ask, (ana, bo), ("Ana?", "Bo?"), ("anas", "bos")))

    by_person: dict[str, list[dict[str, Any]]] = {ANA: [], BO: []}
    for request in delegating.gateway_requests:
        by_person[request["claims"]["sub"]].append(request)
    assert {request["claims"]["email"] for request in by_person[BO]} == {"bo@example.com"}
    sessions, assertions = (
        [{of(request) for request in requests} - {None} for requests in by_person.values()]
        for of in (lambda r: r["headers"].get("mcp-session-id"), lambda r: r["claims"]["jti"])
    )
    assert [len(ids) for ids in (*sessions, *assertions)] == [1, 1, 1, 1]
    assert sessions[0] != sessions[1]
    assert assertions[0] != assertions[1]
    [anas], [bos] = agent_spans("anas"), agent_spans("bos")
    assert (anas["attrs"]["gatewayTools"], bos["attrs"]["gatewayTools"]) == (["bq-finance_run_query"], [])


def test_a_long_run_gets_new_assertions(ana: httpx.Client, delegating: World, advance: Callable[[float], None]) -> None:
    """The agent queries at once, 3 minutes later and 5 minutes after that, on one connection."""
    waits = iter([0, 180, 300])
    usual = delegating.model

    def model(messages: list[dict[str, Any]]) -> Any:
        if "finance domain agent" in messages[0]["content"] and (wait := next(waits, None)) is not None:
            advance(wait)
            return [call("bq-finance_run_query", sql="SELECT 1")]
        return usual(messages)

    delegating.model = model
    ask(ana, "What was revenue?")

    [turn] = db.list_turns("c1")
    queries = [span for span in turn["spans"] if span["name"] == "bq-finance_run_query"]
    assert [span["status"] for span in queries] == ["ok"] * 3
    calls = [request for request in delegating.gateway_requests if request["body"].get("method") == "tools/call"]
    first, second, third = (request["claims"] for request in calls)
    assert first == second  # still good
    assert third["jti"] != first["jti"]
    assert third["iat"] > first["exp"]
    changing = ("jti", "iat", "exp")
    assert [{k: v for k, v in claims.items() if k not in changing} for claims in (first, third)] == [
        {k: v for k, v in first.items() if k not in changing}
    ] * 2
    assert len({request["headers"].get("mcp-session-id") for request in calls}) == 1


def test_an_assertion_is_renewed_before_it_expires(delegating: World, advance: Callable[[float], None]) -> None:
    credential = delegation.Assertion(Person(ANA, "ana@example.com"), "finance", "run-1")

    def sent() -> str:
        return next(credential.auth_flow(httpx2.Request("POST", "http://gateway.test"))).headers["authorization"]

    first = sent()
    advance(delegation.LIFETIME_S - delegation.RENEW_S - 5)
    assert sent() == first
    advance(10)
    assert sent() != first


@pytest.mark.parametrize("method", ["initialize", "tools/list", "tools/call"])
def test_a_refused_person_has_no_access(ana: httpx.Client, delegating: World, method: str) -> None:
    """Also when the gateway takes them out in the middle of a run. The service account key is never tried instead."""
    delegating.gateway_refuses = lambda claims, body: body.get("method") == method
    chunks = ask(ana, "What was revenue?")

    refusal = (
        "NoAccess: The person who asked has no access through the Finance agent: MCP gateway: HTTP 403: not in the"
    )
    assert failure(chunks).startswith(refusal)
    assert chunks[-1]["type"] == "finish"
    told = [message["content"] for message in delegating.model_requests[-1]["messages"] if message["role"] == "tool"]
    assert told == [failure(chunks)]
    assert all("claims" in request for request in delegating.gateway_requests)
    assert not {"mcpk_finance", "mcpk_base"} & set(tokens(delegating))


def test_an_assertion_the_gateway_does_not_trust_is_the_platforms_fault(ana: httpx.Client, delegating: World) -> None:
    delegating.gateway_trusts = ec.generate_private_key(ec.SECP256R1()).public_key()
    error = failure(ask(ana, "What was revenue?"))
    assert "The platform's credential for the Finance agent was not accepted." in error
    assert "MCP gateway: HTTP 401: InvalidSignatureError" in error
    assert "NoAccess" not in error
    assert "no access" not in error
    assert not {"mcpk_finance", "mcpk_base"} & set(tokens(delegating))


@pytest.mark.parametrize("mode", ["service-key", "person-assertion"])
def test_only_the_owner_asks_in_a_conversation(
    ana: httpx.Client, delegating: World, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """An admin reads it, but an answer with the admin's rights would be there for the owner to read."""
    monkeypatch.setenv("MCP_GATEWAY_CREDENTIAL", mode)
    if mode == "service-key":
        delegating.gateway_trusts = None
    ask(ana, "What was revenue?")
    pages = ("/api/conversations/c1", "/api/conversations/c1/trace")
    before = [ana.get(page).json() for page in pages]
    reached = len(delegating.model_requests), len(delegating.gateway_requests)

    for email, status, readable in (("root@example.com", 403, 200), ("bo@example.com", 404, 404)):
        other = sign_in(ana, email)
        assert other.post("/api/chat", json=question("And costs?")).status_code == status
        assert [other.get(page).status_code for page in pages] == [readable] * 2

    owner = sign_in(ana)
    assert [owner.get(page).json() for page in pages] == before
    assert (len(delegating.model_requests), len(delegating.gateway_requests)) == reached
    assert ask(owner, "And costs?")[-1]["type"] == "finish"


@pytest.mark.parametrize("refused", [False, True])
def test_neither_key_nor_assertion_is_stored_or_logged(
    ana: httpx.Client, delegating: World, refused: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Even when the gateway's refusal repeats the credential, as the stand-in's does."""
    delegating.gateway_refuses = lambda claims, body: refused
    with caplog.at_level(logging.DEBUG):
        ask(ana, "What was revenue?")
    kept = json.dumps([db.list_turns("c1"), db.get_conversation("c1")]) + caplog.text
    assert ("Bearer [credential]" in kept) == refused
    secrets = [*tokens(delegating), *PEM.splitlines()[1:-1]]
    assert len(secrets) > 2
    for secret in secrets:
        assert secret not in kept


def test_the_tool_api_names_no_person(visitor: httpx.Client, delegating: World) -> None:
    delegating.gateway_trusts = None
    answer = visitor.post("/api/agent", json={"message": "Revenue?"}, headers=KEY).json()
    assert answer["status"] == "done"
    assert tokens(delegating) == ["mcpk_evals"]
    [agent] = agent_spans(answer["conversationId"])
    assert agent["attrs"]["gatewayCredential"] == "service-key"


@pytest.mark.parametrize("mode", ["", "service-key"])
def test_by_default_the_agents_key_is_sent(
    ana: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("MCP_GATEWAY_CREDENTIAL", mode)
    ask(ana, "What was revenue?")
    assert tokens(world) == ["mcpk_finance"]


def test_the_key_may_be_a_file(
    ana: httpx.Client, delegating: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "key.pem").write_text(PEM)
    monkeypatch.setenv("MCP_ASSERTION_KEY", str(tmp_path / "key.pem"))
    ask(ana, "What was revenue?")
    assert agent_spans()[0]["status"] == "ok"


@pytest.mark.parametrize(
    ("name", "value", "said"),
    [
        ("MCP_GATEWAY_CREDENTIAL", "person", 'must be "service-key" or "person-assertion"'),
        ("MCP_ASSERTION_ISSUER", "", "Missing environment variable MCP_ASSERTION_ISSUER"),
        ("MCP_ASSERTION_AUDIENCE", "", "Missing environment variable MCP_ASSERTION_AUDIENCE"),
        ("MCP_ASSERTION_KEY_ID", "", "Missing environment variable MCP_ASSERTION_KEY_ID"),
        ("MCP_ASSERTION_KEY", "", "Missing environment variable MCP_ASSERTION_KEY"),
        ("MCP_ASSERTION_KEY", "pasted-wrong", "neither a PEM private key nor the path of a readable file"),
        ("MCP_ASSERTION_KEY", PEM.replace("\n", "\n!", 2), "not an unencrypted PEM private key"),
        ("MCP_ASSERTION_KEY", pem(SIGNING_KEY, BestAvailableEncryption(b"x")), "not an unencrypted PEM private key"),
        ("MCP_ASSERTION_KEY", pem(ec.generate_private_key(ec.SECP384R1())), "must be a P-256 key"),
        ("MCP_ASSERTION_KEY", pem(rsa.generate_private_key(65537, 2048)), "must be a P-256 key"),
    ],
)
def test_wrong_settings_reach_no_gateway(
    ana: httpx.Client, delegating: World, monkeypatch: pytest.MonkeyPatch, name: str, value: str, said: str
) -> None:
    monkeypatch.setenv(name, value)
    error = failure(ask(ana, "What was revenue?"))
    assert said in error
    assert "pasted-wrong" not in error
    assert delegating.gateway_requests == []
