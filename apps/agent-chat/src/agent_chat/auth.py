"""Simple auth for the PoC (decision G31): a user list in APP_USERS, a login form and a signed session cookie.

The app reaches the MCP gateway with service accounts, not with the person's identity (G32, G34).
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from . import settings

COOKIE = "agent_chat_session"
MAX_AGE_S = 60 * 60 * 12


@dataclass(frozen=True)
class User:
    email: str
    is_admin: bool

    def can_see(self, owner: str) -> bool:
        """Who may read a conversation's messages and traces (G22)."""
        return self.is_admin or owner == self.email


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _scrypt(password: str, salt: bytes, length: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=length)


def password_matches(email: str, password: str) -> bool:
    """Hash format: scrypt.<salt base64url>.<hash base64url>, no `$`: .env loaders and GitLab CI expand `$name`."""
    match settings.pairs("APP_USERS").get(email.strip().lower(), "").split("."):
        case ["scrypt", salt, stored] if salt and stored:
            expected = _decode(stored)
            return hmac.compare_digest(_scrypt(password, _decode(salt), len(expected)), expected)
    return False


def print_app_user() -> None:
    """Prints an APP_USERS entry: uv run agent-chat-hash-password <email> <password>"""
    if len(sys.argv) != 3:
        sys.exit("usage: agent-chat-hash-password <email> <password>")
    salt = secrets.token_bytes(16)
    print(f"{sys.argv[1].lower()}:scrypt.{_encode(salt)}.{_encode(_scrypt(sys.argv[2], salt, 32))}")


def _sign(payload: str) -> str:
    return _encode(hmac.digest(settings.required("SESSION_SECRET").encode(), payload.encode(), "sha256"))


def start_session(request: Request, response: Response, email: str) -> None:
    session = {"email": email.strip().lower(), "exp": int((time.time() + MAX_AGE_S) * 1000)}
    payload = _encode(json.dumps(session).encode())
    response.set_cookie(
        COOKIE,
        f"{payload}.{_sign(payload)}",
        max_age=MAX_AGE_S,
        httponly=True,
        samesite="lax",
        secure=request.url.hostname
        not in ("localhost", "127.0.0.1"),  # Safari drops Secure cookies on http://localhost
    )


def current_user(request: Request) -> User | None:
    payload, _, signature = request.cookies.get(COOKIE, "").partition(".")
    if not payload or not hmac.compare_digest(signature.encode(), _sign(payload).encode()):
        return None
    session = json.loads(_decode(payload))
    email = session["email"]
    # Removing someone from APP_USERS ends their session at the next request.
    if session["exp"] < time.time() * 1000 or email not in settings.pairs("APP_USERS"):
        return None
    return User(email, email in {admin.lower() for admin in settings.names("ADMIN_EMAILS")})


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


def return_path(target: str | None) -> str:
    """Where to go after signing in: a plain path of this site (/business-context/), perhaps with what is open on that
    page (#/products/acme), else the chat."""
    return target if target and re.fullmatch(r"(/[\w-]+)+/?(#[!-~]*)?", target, re.ASCII) else "/"


def api_caller(request: Request) -> str | None:
    """For the tool API (G33): the API key's name, or None."""
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme != "Bearer" or not key.strip():
        return None
    for name, expected in settings.pairs("API_KEYS").items():
        if hmac.compare_digest(key.strip().encode(), expected.encode()):
            return name
    return None
