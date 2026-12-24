"""Sessions: who signed in at the provider (oidc.py), in a signed cookie; and programs' API keys.

The app reaches the MCP gateway with service accounts (G32, G34), or names the person to it (delegation.py).
"""

import base64
import hmac
import json
import re
import time
from dataclasses import asdict, dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response

from ..core import settings
from . import oidc

COOKIE = "agent_chat_session"
MAX_AGE_S = 60 * 60 * 12
# A sign-in under way: only its own two addresses get this cookie, for as long as signing in at the provider may take.
ATTEMPT_COOKIE = "agent_chat_sign_in"
ATTEMPT_PATH = "/api/login"
ATTEMPT_MAX_AGE_S = 60 * 10


@dataclass(frozen=True)
class User:
    email: str
    is_admin: bool
    subject: str  # the provider's id for the person (the ID token's `sub`)

    def can_see(self, owner: str) -> bool:
        """Who may read a conversation's messages and traces (G22)."""
        return self.is_admin or owner == self.email


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(cookie: str, payload: str) -> str:
    """For one cookie only: what is signed as a sign-in under way is no session."""
    return _encode(hmac.digest(settings.required("SESSION_SECRET").encode(), f"{cookie}.{payload}".encode(), "sha256"))


def _keep(request: Request, response: Response, cookie: str, content: dict[str, Any], max_age: int, path: str) -> None:
    content = content | {"exp": int((time.time() + max_age) * 1000)}
    payload = _encode(json.dumps(content).encode())
    response.set_cookie(
        cookie,
        f"{payload}.{_sign(cookie, payload)}",
        max_age=max_age,
        path=path,
        httponly=True,
        samesite="lax",
        secure=request.url.hostname
        not in ("localhost", "127.0.0.1"),  # Safari drops Secure cookies on http://localhost
    )


def _kept(request: Request, cookie: str) -> dict[str, Any] | None:
    payload, _, signature = request.cookies.get(cookie, "").partition(".")
    if not payload or not hmac.compare_digest(signature.encode(), _sign(cookie, payload).encode()):
        return None
    content = json.loads(_decode(payload))
    return content if content["exp"] >= time.time() * 1000 else None


def start_attempt(request: Request, response: Response, attempt: oidc.Attempt, next: str) -> None:
    _keep(request, response, ATTEMPT_COOKIE, asdict(attempt) | {"next": next}, ATTEMPT_MAX_AGE_S, ATTEMPT_PATH)


def current_attempt(request: Request) -> tuple[oidc.Attempt, str] | None:
    """The sign-in this browser began, and where to go after it."""
    if not (kept := _kept(request, ATTEMPT_COOKIE)):
        return None
    return oidc.Attempt(kept["state"], kept["nonce"], kept["verifier"]), kept["next"]


def end_attempt(response: Response) -> None:
    response.delete_cookie(ATTEMPT_COOKIE, path=ATTEMPT_PATH)


def start_session(request: Request, response: Response, person: oidc.Person) -> None:
    _keep(request, response, COOKIE, {"email": person.email, "sub": person.subject}, MAX_AGE_S, "/")


def current_user(request: Request) -> User | None:
    session = _kept(request, COOKIE)
    # Taking someone out of OIDC_ALLOWED_EMAILS or OIDC_ALLOWED_DOMAIN ends their session at their next request.
    if not session or not oidc.allowed(session["email"]):
        return None
    email = session["email"]
    return User(email, is_admin(email), session["sub"])


def is_admin(email: str) -> bool:
    return email in {admin.lower() for admin in settings.names("ADMIN_EMAILS")}


async def _signed_in(request: Request) -> User:
    if user := current_user(request):
        return user
    raise HTTPException(401, "Not signed in.")


async def own_pages_only(request: Request) -> None:
    """The session cookie is SameSite=Lax, and every *.internal.example app counts as the same site: it alone doesn't
    prove that a change was asked for on one of this app's own pages."""
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403, "Changes are made from the page itself.")


SignedIn = Annotated[User, Depends(_signed_in)]


async def _admin(user: SignedIn) -> User:
    """404 for everyone else, so that the existence of what is behind it isn't advertised."""
    if not user.is_admin:
        raise HTTPException(404, "Not found.")
    return user


Admin = Annotated[User, Depends(_admin)]


def return_path(target: str | None) -> str:
    """Where to go after signing in: a plain path of this site (/business-context/), perhaps with what is open on that
    page (#/products/acme), else the chat."""
    return target if target and re.fullmatch(r"(/[\w-]+)+/?(#[!-~]*)?", target, re.ASCII) else "/"


@dataclass(frozen=True)
class ApiCaller:
    """A program using the tool API or starting a workflow, known by the name of its API key."""

    name: str

    @property
    def owner(self) -> str:
        """Of its conversations and traces."""
        return f"api:{self.name}"


def api_caller(request: Request) -> ApiCaller | None:
    """For the tool API (G33) and starting workflows: whose API key the request has, or None."""
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme != "Bearer" or not key.strip():
        return None
    for name, expected in settings.pairs("API_KEYS").items():
        if hmac.compare_digest(key.strip().encode(), expected.encode()):
            return ApiCaller(name)
    return None
