import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import sign_in
from standins import STRANGERS_KEY, World


def signed(cookie: str, content: dict[str, Any], expires_in: float = 60, secret: str = "a-secret") -> dict[str, str]:
    """A cookie as the server signs it."""
    payload = base64.urlsafe_b64encode(json.dumps(content | {"exp": int((time.time() + expires_in) * 1000)}).encode())
    signature = hmac.digest(secret.encode(), cookie.encode() + b"." + payload.rstrip(b"="), hashlib.sha256)
    return {"cookie": f"{cookie}={payload.decode().rstrip('=')}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"}  # fmt: skip


def session(email: str = "ana@example.com", **how: Any) -> dict[str, str]:
    return signed("agent_chat_session", {"email": email, "sub": "id-1"}, **how)


def to_the_provider(visitor: httpx.Client, **params: str) -> str:
    """The first half: the address the provider sends the browser back to."""
    return visitor.get(visitor.get("/api/login", params=params).headers["location"]).headers["location"]


def problem(answer: httpx.Response) -> str:
    """Why the browser is back at the sign-in page, signed out."""
    assert answer.status_code == 303
    assert "agent_chat_session" not in answer.headers.get("set-cookie", "")
    back = urlsplit(answer.headers["location"])
    assert back.path == "/login"
    return parse_qs(back.query)["error"][0]


def test_signing_in_and_out(visitor: httpx.Client, world: World) -> None:
    assert visitor.get("/api/conversations").status_code == 401

    start = visitor.get("/api/login")
    assert start.status_code == 303
    assert {"HttpOnly", "SameSite=lax", "Path=/api/login", "Max-Age=600"} <= set(
        start.headers["set-cookie"].split("; ")
    )
    asked = {name: value for name, [value] in parse_qs(urlsplit(start.headers["location"]).query).items()}
    assert (asked["response_type"], asked["scope"], asked["code_challenge_method"]) == ("code", "openid email", "S256")

    world.person = "Ana@Example.com"
    answer = visitor.get(visitor.get(start.headers["location"]).headers["location"])
    assert (answer.status_code, answer.headers["location"]) == (303, "/")
    kept, ended = answer.headers.get_list("set-cookie")
    assert {"HttpOnly", "SameSite=lax", "Path=/", "Max-Age=43200"} <= set(kept.split("; "))
    assert ended.startswith('agent_chat_sign_in=""')
    payload = visitor.cookies["agent_chat_session"].partition(".")[0]
    content = json.loads(base64.urlsafe_b64decode(payload + "=="))
    assert (content["email"], content["sub"]) == ("ana@example.com", "id-of-Ana@Example.com")
    assert visitor.get("/api/conversations").json() == {
        "email": "ana@example.com",
        "isAdmin": False,
        "conversations": [],
    }

    visitor.post("/api/logout")
    assert visitor.get("/api/conversations").status_code == 401


@pytest.mark.parametrize(
    ("claims", "signing", "logged"),
    [
        ({}, {"key": STRANGERS_KEY}, "InvalidSignatureError"),
        ({}, {"headers": {"kid": "key-2"}}, "signed with key 'key-2'"),
        ({}, {"key": None, "algorithm": "none"}, "InvalidAlgorithmError"),
        ({}, {"key": "a client/secret, padded to 32 bytes", "algorithm": "HS256"}, "InvalidAlgorithmError"),
        ({"iss": "https://other.test"}, {}, "InvalidIssuerError"),
        ({"aud": "another-app"}, {}, "InvalidAudienceError"),
        ({"aud": ["an-app", "another-app"], "azp": "another-app"}, {}, "issued to another app"),
        ({"nonce": "another"}, {}, "nonce"),
        ({"nonce": None}, {}, "nonce"),
        ({"exp": int(time.time()) - 3600}, {}, "ExpiredSignatureError"),
        ({"exp": None}, {}, "MissingRequiredClaimError"),
        ({"sub": None}, {}, "MissingRequiredClaimError"),
    ],
)
def test_an_id_token_that_does_not_check_out(
    visitor: httpx.Client,
    world: World,
    caplog: pytest.LogCaptureFixture,
    claims: dict[str, Any],
    signing: dict[str, Any],
    logged: str,
) -> None:
    world.claims, world.signing = claims, signing
    assert problem(visitor.get(to_the_provider(visitor))) == "failed"
    assert logged in caplog.text
    assert visitor.get("/api/conversations").status_code == 401


def test_only_a_verified_email_of_the_allowed_domain(
    visitor: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for claims in (
        {"email": "ana@other.test"},
        {"email": "ana@sub.example.com"},
        {"email": "ana@example.com@other.test"},
        {"email": "ana@notexample.com"},
        {"email": ""},
        {"email_verified": False},
    ):
        world.claims = claims
        assert problem(visitor.get(to_the_provider(visitor))) == "refused", claims

    world.claims = {}
    sign_in(visitor)
    monkeypatch.setenv("OIDC_ALLOWED_DOMAIN", "other.test")
    assert visitor.get("/api/conversations").status_code == 401


def test_the_people_on_the_list_may_sign_in_until_they_are_taken_off(
    visitor: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OIDC_ALLOWED_EMAILS", "bo@third.test, Ana@Other.test")
    sign_in(visitor)  # the domain counts beside the list
    sign_in(visitor, "ana@other.test")
    assert visitor.get("/api/conversations").json()["email"] == "ana@other.test"
    world.person = "eve@other.test"
    assert problem(visitor.get(to_the_provider(visitor))) == "refused"

    assert visitor.get("/api/conversations").status_code == 200
    monkeypatch.setenv("OIDC_ALLOWED_EMAILS", "bo@third.test")
    assert visitor.get("/api/conversations").status_code == 401


def test_nobody_signs_in_while_nobody_is_allowed(
    visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from agent_chat import main
    from agent_chat.run import runs

    async def nothing() -> None: ...

    async def start() -> None:
        async with main.lifespan(main.app):
            pass

    monkeypatch.setattr(runs, "close", nothing)  # the other tests' server shares the runs
    asyncio.run(start())
    assert "Nobody can sign in" not in caplog.text
    monkeypatch.setenv("OIDC_ALLOWED_DOMAIN", "")
    asyncio.run(start())
    assert "Nobody can sign in" in caplog.text
    assert problem(visitor.get(to_the_provider(visitor))) == "refused"
    assert visitor.get("/api/conversations", headers=session()).status_code == 401


@pytest.mark.parametrize("missing", ["email", "email_verified"])
def test_a_thin_id_token_leaves_the_email_to_user_info(visitor: httpx.Client, world: World, missing: str) -> None:
    world.claims = {missing: None}
    sign_in(visitor)
    assert visitor.get("/api/conversations").json()["email"] == "ana@example.com"
    visitor.post("/api/logout")

    for user_info, reason in (
        ({"sub": "id-of-someone-else"}, "failed"),
        ({"sub": None}, "failed"),
        ({"email": None}, "refused"),
        ({"email": "ana@other.test"}, "refused"),
        ({"email_verified": None}, "refused"),
        ({"email_verified": False}, "refused"),
    ):
        world.user_info = user_info
        assert problem(visitor.get(to_the_provider(visitor))) == reason, user_info

    world.user_info, world.discovery = {}, {"userinfo_endpoint": None}
    assert problem(visitor.get(to_the_provider(visitor))) == "refused"


def test_the_answer_counts_once_and_only_in_the_browser_that_asked(visitor: httpx.Client) -> None:
    back = to_the_provider(visitor)
    state = parse_qs(urlsplit(back).query)["state"][0]
    with httpx.Client(base_url=visitor.base_url) as elsewhere:
        assert problem(elsewhere.get(back)) == "failed"
    assert problem(visitor.get(back.replace(state, "another"))) == "failed"
    assert visitor.get(back).headers["location"] == "/"  # that left the attempt as it was
    visitor.post("/api/logout")

    back = to_the_provider(visitor)
    attempt = visitor.cookies["agent_chat_sign_in"]
    assert visitor.get(back).headers["location"] == "/"
    visitor.post("/api/logout")
    assert problem(visitor.get(back)) == "failed"
    replayed = {"cookie": f"agent_chat_sign_in={attempt}"}
    assert problem(visitor.get(back, headers=replayed)) == "failed"  # the provider refuses the code


def test_an_older_tabs_answer_leaves_the_newer_sign_in(visitor: httpx.Client) -> None:
    older, newer = to_the_provider(visitor), to_the_provider(visitor, next="/debug")
    state = parse_qs(urlsplit(older).query)["state"][0]
    assert problem(visitor.get(older)) == "failed"
    assert problem(visitor.get("/api/login/callback", params={"error": "access_denied", "state": state})) == "failed"
    assert visitor.get(newer).headers["location"] == "/debug"


def test_a_sign_in_under_way_expires_and_is_no_session(visitor: httpx.Client) -> None:
    content = {"state": "s", "nonce": "n", "verifier": "v", "next": "/", "email": "ana@example.com", "sub": "id-1"}
    late = signed("agent_chat_sign_in", content, expires_in=-1)
    assert problem(visitor.get("/api/login/callback?state=s&code=c", headers=late)) == "failed"
    [attempt] = signed("agent_chat_sign_in", content).values()
    as_session = {"cookie": attempt.replace("agent_chat_sign_in", "agent_chat_session")}
    assert visitor.get("/api/conversations", headers=as_session).status_code == 401


def test_the_provider_says_no_or_nothing(
    visitor: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for error, reason in (("access_denied", "refused"), ("server_error", "failed")):
        state = parse_qs(urlsplit(to_the_provider(visitor, next="/debug")).query)["state"][0]
        answer = visitor.get("/api/login/callback", params={"error": error, "state": state})
        assert problem(answer) == reason
        assert answer.headers["location"].endswith("&next=%2Fdebug")

    back = to_the_provider(visitor)
    world.provider_status = 503
    assert problem(visitor.get(back)) == "unavailable"
    assert problem(visitor.get("/api/login")) == "unavailable"
    world.provider_status = 0
    world.discovery = {"issuer": "https://other.test"}
    assert problem(visitor.get("/api/login")) == "unavailable"
    world.discovery = {}

    back = to_the_provider(visitor)
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "a-wrong-one")
    with caplog.at_level(logging.WARNING, "uvicorn.error"):
        assert problem(visitor.get(back)) == "failed"
    assert "invalid_client" in caplog.text and "a-wrong-one" not in caplog.text
    monkeypatch.setenv("OIDC_ISSUER", "http://127.0.0.1:9")
    assert problem(visitor.get("/api/login")) == "unavailable"


def test_the_cookies_are_secure_except_on_localhost(visitor: httpx.Client) -> None:
    deployed = {"host": "internal-platform.internal.example"}
    assert "Secure" not in visitor.get("/api/login").headers["set-cookie"]
    assert "Secure" in visitor.get("/api/login", headers=deployed).headers["set-cookie"]
    assert "Secure" not in visitor.get(to_the_provider(visitor)).headers["set-cookie"]
    back = to_the_provider(visitor)
    assert "Secure" in visitor.get(back, headers=deployed).headers.get_list("set-cookie")[0]


def test_only_a_valid_session_counts(visitor: httpx.Client) -> None:
    def status(headers: dict[str, str]) -> int:
        return visitor.get("/api/conversations", headers=headers).status_code

    assert status(session()) == 200
    assert status(session(expires_in=-1)) == 401
    assert status(session(secret="other")) == 401
    assert status(session("ana@gone.test")) == 401
    for broken in ("", "x", "x.y", ".", "x.ž"):
        assert status({"cookie": f"agent_chat_session={broken}".encode()}) == 401


def test_signing_in_returns_to_a_page_of_this_site_only(visitor: httpx.Client) -> None:
    evil = [
        "//evil.test",
        "https://evil.test/",
        "/\\evil.test",
        "/.//evil.test",
        "/\t/evil.test",
        "/a\n",
        "javascript:alert(1)",
        "",
        "//evil.test#/a",
        "https://evil.test/#/a",
        "/a#\n",
        "/a#b c",
        "#/a",
    ]
    linked = "/business-context/#/products/acme/files/50%25%20off.md"  # a file the business-context page has open
    fine = ["/business-context/", linked]
    for target, expected in [*((good, good) for good in fine), *((bad, "/") for bad in evil)]:
        assert visitor.get(to_the_provider(visitor, next=target)).headers["location"] == expected
        # Already signed in, the sign-in page sends you on.
        assert visitor.get("/login", params={"next": target}).headers["location"] == expected


def test_a_change_comes_only_from_this_sites_own_pages(ana: httpx.Client) -> None:
    for site in ("same-site", "cross-site", "none", None):
        headers = {"sec-fetch-site": site} if site else {}
        with httpx.Client(base_url=ana.base_url, cookies=ana.cookies, headers=headers) as elsewhere:
            for method, path in [("POST", "/api/chat"), ("POST", "/api/logout"), ("POST", "/api/chat/x/stop"), ("POST", "/api/prompts/x"),
                                 ("DELETE", "/api/conversations/x"), ("PUT", "/business-context/api/v1/products/a")]:  # fmt: skip
                assert elsewhere.request(method, path).status_code == 403, (method, path, site)


def test_pages(visitor: httpx.Client) -> None:
    for path in (
        "/",
        "/login",
        "/c/1",
        "/debug",
        "/debug/1",
        "/admin/prompts",
        "/business-context",
        "/business-context/",
    ):
        page = visitor.get(path)
        assert (page.status_code, page.text) == (200, "the page")
        assert visitor.head(path).status_code == 200
        assert page.headers["cache-control"] == "no-cache"
        assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "immutable" in visitor.get("/assets/index-1a2b.js").headers["cache-control"]
    missing = visitor.get("/assets/gone.js")
    assert (missing.status_code, missing.headers["cache-control"]) == (404, "no-cache")
    assert visitor.get("/nowhere").status_code == 404


def test_people_see_their_own_conversations_and_admins_everyones(ana: httpx.Client) -> None:
    from agent_chat.core import db

    db.create_conversation("a", "ana@example.com", "Ana's")
    db.create_conversation("b", "bo@example.com", "Bo's")

    def titles(client: httpx.Client, **params: str) -> set[str]:
        return {c["title"] for c in client.get("/api/conversations", params=params).json()["conversations"]}

    assert titles(ana) == titles(ana, everyone="true") == {"Ana's"}
    assert ana.get("/api/conversations/new").json() == {"messages": [], "running": False}
    for path in ("/api/conversations/b", "/api/conversations/b/trace", "/api/conversations/new/trace"):
        assert ana.get(path).status_code == 404
    assert ana.delete("/api/conversations/b").status_code == 404
    question = {"id": "b", "message": {"id": "m", "role": "user", "parts": [{"type": "text", "text": "hi"}]}}
    assert ana.post("/api/chat", json=question).status_code == 404

    root = sign_in(ana, "root@example.com")
    assert titles(root) == set()
    assert titles(root, everyone="true") == {"Ana's", "Bo's"}
    assert root.get("/api/conversations/b/trace").json() == {"owner": "bo@example.com", "title": "Bo's", "turns": []}
    assert root.delete("/api/conversations/b").status_code == 200
    assert titles(root, everyone="true") == {"Ana's"}
