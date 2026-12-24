import base64
import hashlib
import hmac
import json
import subprocess
import sys
import time

import httpx
import pytest
from conftest import sign_in

from agent_chat import auth


def cookie(email: str, expires_in: float = 60, secret: str = "a-secret") -> dict[str, str]:
    """A session as the TypeScript server signed it: people stay signed in over the change of servers."""
    session = json.dumps({"email": email, "exp": int((time.time() + expires_in) * 1000)}, separators=(",", ":"))
    payload = base64.urlsafe_b64encode(session.encode()).decode().rstrip("=")
    signature = hmac.digest(secret.encode(), payload.encode(), hashlib.sha256)
    return {"cookie": f"agent_chat_session={payload}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"}


def test_signing_in_and_out(visitor: httpx.Client) -> None:
    assert visitor.get("/api/conversations").status_code == 401
    for wrong in (
        {"email": "ana@example.com", "password": "no"},
        {"email": "who@example.com", "password": "a-password"},
    ):
        assert visitor.post("/api/login", json=wrong).status_code == 401

    answer = visitor.post("/api/login", json={"email": " Ana@Example.com", "password": "a-password"})
    assert answer.json() == {"next": "/"}
    assert {"HttpOnly", "SameSite=lax", "Path=/"} <= set(answer.headers["set-cookie"].split("; "))
    assert visitor.get("/api/conversations").json() == {
        "email": "ana@example.com",
        "isAdmin": False,
        "conversations": [],
    }

    visitor.post("/api/logout")
    assert visitor.get("/api/conversations").status_code == 401


def test_the_cookie_is_secure_except_on_localhost(visitor: httpx.Client) -> None:
    body = {"email": "ana@example.com", "password": "a-password"}
    assert "Secure" not in visitor.post("/api/login", json=body).headers["set-cookie"]
    deployed = visitor.post("/api/login", json=body, headers={"host": "internal-platform.internal.example"})
    assert "Secure" in deployed.headers["set-cookie"]


def test_only_a_valid_session_counts(visitor: httpx.Client) -> None:
    def status(headers: dict[str, str]) -> int:
        return visitor.get("/api/conversations", headers=headers).status_code

    assert status(cookie("ana@example.com")) == 200
    assert status(cookie("ana@example.com", expires_in=-1)) == 401
    assert status(cookie("ana@example.com", secret="other")) == 401
    assert status(cookie("gone@example.com")) == 401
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
        body = {"email": "ana@example.com", "password": "a-password", "next": target}
        assert visitor.post("/api/login", json=body).json() == {"next": expected}
        # Already signed in, the sign-in page sends you on.
        assert visitor.get("/login", params={"next": target}).headers["location"] == expected


def test_a_change_comes_only_from_this_sites_own_pages(ana: httpx.Client) -> None:
    for site in ("same-site", "cross-site", "none", None):
        headers = {"sec-fetch-site": site} if site else {}
        with httpx.Client(base_url=ana.base_url, cookies=ana.cookies, headers=headers) as elsewhere:
            for method, path in [("POST", "/api/chat"), ("POST", "/api/login"), ("POST", "/api/logout"), ("POST", "/api/chat/x/stop"), ("POST", "/api/prompts/x"),
                                 ("DELETE", "/api/conversations/x"), ("PUT", "/business-context/api/v1/products/a")]:  # fmt: skip
                assert elsewhere.request(method, path).status_code == 403, (method, path, site)


def test_hash_password_makes_a_working_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    code = "from agent_chat.auth import print_app_user; print_app_user()"
    made = subprocess.run(
        [sys.executable, "-c", code, "New@example.com", "p:w,1"], capture_output=True, text=True, check=True
    )
    monkeypatch.setenv("APP_USERS", made.stdout.strip())
    assert auth.password_matches("new@example.com", "p:w,1")
    assert not auth.password_matches("new@example.com", "p:w")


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
    from agent_chat import db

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
