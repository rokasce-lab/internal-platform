"""Stand-ins for what the app calls over HTTP: nexos.ai's models, the MCP gateway, business-context-service and the
sign-in provider. Also a workflow whose steps do what a test wants."""

import asyncio
import json
import threading
import time
from base64 import b64encode, urlsafe_b64encode
from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar
from hashlib import sha256
from inspect import isawaitable
from typing import Any
from urllib.parse import parse_qs, quote, urlencode

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agent_chat.run.workflows import ServiceIdentity, Step, StepContext, Workflow

_asking: ContextVar[str] = ContextVar("asking", default="")  # the `sub` of the assertion a request came with


class Gateway(MCPServer):
    async def list_tools(self) -> list[Any]:
        hidden = world.hidden_tools.get(_asking.get(), ())
        return [tool for tool in await super().list_tools() if tool.name not in hidden]


gateway = Gateway("gateway")


@gateway.tool(name="bq-finance_run_query")
def run_query(sql: str) -> str:
    """Runs SQL."""
    if "missing" in sql:
        raise ToolError("no such table")
    return "revenue: 42"


@gateway.tool(name="bq-nordsec-base_run_query")
def other_query(sql: str) -> str:
    """Runs SQL elsewhere."""
    return "users: 7"


@gateway.tool(name="crm_find")
def find(customer: str) -> str:
    """Finds a customer."""
    return "customers: 3"


@gateway.tool(name="crm_lookup")
def lookup(customer: str) -> dict[str, Any]:
    """Looks a customer up: a tool for workflows, with a structured result."""
    if customer == "nobody":
        raise ToolError("no such customer")
    return {"customer": customer, "open_deals": 3}


@gateway.tool(name="crm_note", structured_output=False)
def note(customer: str, text: str) -> str:
    """Adds a note to a customer: a tool whose result is only text."""
    return f"noted for {customer}"


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"name": name, "arguments": json.dumps(arguments)}


def usual_model(messages: list[dict[str, Any]]) -> Any:
    """Finance questions go to the finance agent, which runs one query."""
    orchestrator, last = "You are the orchestrator" in messages[0]["content"], messages[-1]
    if last["role"] == "tool":
        return f"In short, {last['content']}" if orchestrator else f"I ran it: {last['content']}"
    return (
        [call("finance", task="Revenue in 2026?")] if orchestrator else [call("bq-finance_run_query", sql="SELECT 1")]
    )


CLIENT = ("an-app", "a client/secret")  # the app's registration at the provider
KEY, STRANGERS_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


class World:
    """What the stand-ins do and what reached them."""

    def __init__(self) -> None:
        # Answers a text, tool calls, or a Response; or an awaitable of one of them.
        self.model: Callable[[list[dict[str, Any]]], Any] = usual_model
        self.model_requests: list[dict[str, Any]] = []
        self.delay = 0.0
        self.last_chunk: dict[str, Any] = {}
        self.gateway_requests: list[dict[str, Any]] = []
        self.gateway_status = 0  # an error for every call
        self.gateway_goodbye = 0.0  # seconds to close a session
        self.gateway_trusts: Any = None  # the platform's public key: every call must have an assertion signed with it
        self.gateway_refuses: Callable[[dict[str, Any], dict[str, Any]], bool] = lambda claims, body: False
        self.gateway_sessions: dict[str, str] = {}  # whose each session is: the `sub` it was first used with
        self.hidden_tools: dict[str, set[str]] = {}  # what a person doesn't see, by `sub`
        self.clock: Callable[[], float] = time.time  # the gateway's
        self.service: tuple[int, dict[str, str]] = (200, {})
        self.service_requests: list[dict[str, Any]] = []
        self.person = "ana@example.com"  # who is signed in at the provider
        self.claims: dict[str, Any] = {}  # instead of the ID token's usual ones; None leaves one out
        self.signing: dict[str, Any] = {}  # instead of jwt.encode's usual arguments
        self.user_info: dict[str, Any] = {}  # instead of the UserInfo endpoint's usual claims; None leaves one out
        self.discovery: dict[str, Any] = {}  # instead of the document's usual entries; None leaves one out
        self.provider_status = 0  # an error for every call
        self.codes: dict[str, dict[str, str]] = {}  # what the browser was sent with, by the code it got
        self.errand: dict[str, Callable[[StepContext], Any]] = {}  # what a step of ERRAND does; may return an awaitable
        self.errand_steps: list[StepContext] = []  # what its steps were called with


world = World()


def _errand(name: str, **settings: Any) -> Step:
    async def run(context: StepContext) -> Any:
        world.errand_steps.append(context)
        result = world.errand.get(name, lambda _: f"{name} done")(context)
        return await result if isawaitable(result) else result

    return Step(name, run, **settings)


ERRAND = Workflow(
    "errand",
    "1",
    (_errand("fetch", backoff_s=0.01), _errand("send", attempts=2, backoff_s=0.01, timeout_s=0.3), _errand("report")),
)
# What the errand runs as in the tests that give it a service identity, and that account's key at the gateway.
ERRAND_SERVICE = ServiceIdentity("errand-runner", "ERRAND_GATEWAY_KEY")
ERRAND_KEY = "mcpk_errand"
app = FastAPI(lifespan=lambda _: gateway.session_manager.run())


@app.middleware("http")
async def gateway_moods(request: Request, call_next: Any) -> Response:
    if request.url.path == "/mcp":
        body = json.loads(await request.body() or "{}")
        seen = {"method": request.method, "headers": dict(request.headers), "body": body}
        world.gateway_requests.append(seen)
        if world.gateway_status:
            return Response(f"who are you? {request.headers['authorization']}", world.gateway_status)
        if world.gateway_trusts:
            sent = request.headers["authorization"]
            try:
                seen["claims"] = claims = checked_assertion(sent.removeprefix("Bearer "))
            except jwt.PyJWTError as error:
                return Response(f"{error!r} in {sent}", 401)
            whose = world.gateway_sessions.setdefault(request.headers.get("mcp-session-id", ""), claims["sub"])
            if "mcp-session-id" in request.headers and whose != claims["sub"]:
                return Response("another person's session", 403)
            if world.gateway_refuses(claims, body):
                return Response(f"not in the group: {sent}", 403)
            _asking.set(claims["sub"])
        if request.method == "DELETE":
            await asyncio.sleep(world.gateway_goodbye)
    return await call_next(request)


AUDIENCE = "https://gateway.test"


def checked_assertion(token: str) -> dict[str, Any]:
    """As the gateway is expected to: signed by the platform, for this gateway, and valid now, for 5 minutes at most."""
    if jwt.get_unverified_header(token).get("kid") != "platform-1":
        raise jwt.InvalidKeyError("unknown kid")
    required = ["iss", "sub", "email", "aud", "iat", "exp", "jti", "act", "run_id"]
    options = {"require": required, "verify_exp": False, "verify_iat": False}  # by world.clock instead
    claims = jwt.decode(token, world.gateway_trusts, algorithms=["ES256"], issuer="ai-platform",
                        audience=AUDIENCE, options=options)  # fmt: skip
    if not claims["iat"] <= world.clock() < claims["exp"] <= claims["iat"] + 300:
        raise jwt.ExpiredSignatureError("not valid now")
    return claims


@app.post("/v1/chat/completions")
async def completions(request: Request) -> Response:
    body = await request.json()
    world.model_requests.append(body | {"headers": dict(request.headers)})
    if "x-api-key" in request.headers:
        return JSONResponse({"choices": [{"message": {"content": "7 installs"}}], "usage": {"prompt_tokens": 1}})
    reply = world.model(body["messages"])
    if isawaitable(reply):  # a model that takes its time, or never answers
        reply = await reply
    if isinstance(reply, Response):
        return reply
    if not body.get("stream"):  # a workflow step's plain call (gateways.complete): the whole text at once
        message = {"role": "assistant", "content": reply}
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        return JSONResponse(
            {
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": usage,
            }
        )

    async def chunks() -> AsyncIterator[str]:
        def chunk(delta: dict[str, Any], finish: str | None = None, **more: Any) -> str:
            choices = [{"index": 0, "delta": delta, "finish_reason": finish}]
            whole = {
                "id": "c",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": body["model"],
                "choices": choices,
            }
            return f"data: {json.dumps(whole | more)}\n\n"

        if isinstance(reply, str):
            for word in reply.split(" "):
                await asyncio.sleep(world.delay)
                yield chunk({"content": word + " "})
        else:
            for i, asked in enumerate(reply):
                yield chunk({"tool_calls": [{"index": 0, "id": f"call-{i}-{len(body['messages'])}", "type": "function",
                                             "function": {"name": asked["name"], "arguments": ""}}]})  # fmt: skip
                half = len(asked["arguments"]) // 2
                for piece in (asked["arguments"][:half], asked["arguments"][half:]):
                    yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})
        yield chunk({}, "stop" if isinstance(reply, str) else "tool_calls")
        if world.last_chunk:
            yield chunk({}, **world.last_chunk)
        yield chunk({}, choices=[], usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})
        yield "data: [DONE]\n\n"

    return StreamingResponse(chunks(), media_type="text/event-stream")


@app.api_route("/service/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def service(request: Request) -> Response:
    raw = request.scope["raw_path"].decode() + "?" + request.scope["query_string"].decode()
    seen = {"method": request.method, "url": raw, "headers": dict(request.headers), "body": await request.body()}
    world.service_requests.append(seen)
    status, headers = world.service
    return JSONResponse({"detail": "from the service"}, status, headers)


@app.middleware("http")
async def provider_moods(request: Request, call_next: Any) -> Response:
    if request.url.path.startswith("/sso/") and world.provider_status:
        return Response("not now", world.provider_status)
    return await call_next(request)


@app.get("/sso/.well-known/openid-configuration")
async def discovery(request: Request) -> dict[str, Any]:
    issuer = f"{request.base_url}sso"
    usual = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/keys",
        "userinfo_endpoint": f"{issuer}/userinfo",
    }
    return {name: value for name, value in (usual | world.discovery).items() if value is not None}


@app.get("/sso/userinfo")
async def user_info(request: Request) -> Response:
    if request.headers.get("authorization") != "Bearer an-access-token":
        return JSONResponse({"error": "invalid_token"}, 401)
    usual = {"sub": f"id-of-{world.person}", "email": world.person, "email_verified": True}
    return JSONResponse({name: value for name, value in (usual | world.user_info).items() if value is not None})


@app.get("/sso/keys")
async def keys() -> dict[str, Any]:
    public = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
    return {"keys": [public | {"kid": "key-1", "use": "sig", "alg": "RS256"}]}


@app.get("/sso/authorize")
async def authorize(request: Request) -> Response:
    """The person is signed in already, so the browser goes straight back."""
    asked = dict(request.query_params)
    code = f"code-{len(world.codes)}"
    world.codes[code] = asked
    return RedirectResponse(f"{asked['redirect_uri']}?{urlencode({'code': code, 'state': asked['state']})}", 302)


@app.post("/sso/token")
async def token(request: Request) -> Response:
    form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
    asked = world.codes.pop(form["code"], None)  # good once
    challenge = urlsafe_b64encode(sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
    basic = "Basic " + b64encode(":".join(quote(part, safe="") for part in CLIENT).encode()).decode()
    if request.headers.get("authorization") != basic:
        return JSONResponse({"error": "invalid_client"}, 401)
    if (
        not asked
        or form["grant_type"] != "authorization_code"
        or (asked["code_challenge_method"], asked["code_challenge"]) != ("S256", challenge)
        or asked["redirect_uri"] != form["redirect_uri"]
    ):
        return JSONResponse({"error": "invalid_grant"}, 400)
    now = int(time.time())
    usual = {
        "iss": f"{request.base_url}sso",
        "aud": CLIENT[0],
        "sub": f"id-of-{world.person}",
        "iat": now,
        "exp": now + 300,
        "nonce": asked["nonce"],
        "email": world.person,
        "email_verified": True,
    }
    claims = {name: value for name, value in (usual | world.claims).items() if value is not None}
    signing = {"key": KEY, "algorithm": "RS256", "headers": {"kid": "key-1"}} | world.signing
    id_token = jwt.encode(claims, **signing)
    return JSONResponse({"access_token": "an-access-token", "token_type": "Bearer", "id_token": id_token})


app.mount("/", gateway.streamable_http_app())  # at /mcp


def serve(served: Any, port: int = 0) -> str:
    """Runs an app on its own thread until the tests end; returns its address."""
    server = uvicorn.Server(uvicorn.Config(served, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
