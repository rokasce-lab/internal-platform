"""Sign-in at an OpenID Connect provider: authorization code with PKCE, state and nonce.

Which provider is only configuration (settings.sign_in): its addresses and keys come from the issuer's discovery
document. Both are read at every sign-in, so a provider's new keys count at once; people sign in once in 12 hours.
"""

import hmac
import secrets
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx
import jwt

from . import settings

# Signatures made with a private key only: "none", or HS256 with the public key as the secret, never counts.
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]
CLOCK_SKEW_S = 60
# At most three requests are made for one of the browser's, which the vibe environment's proxy cuts at ~15 s.
TIMEOUT_S = 4


@dataclass(frozen=True)
class Attempt:
    """One sign-in under way: kept in the browser that began it, until the provider sends that browser back."""

    state: str
    nonce: str
    verifier: str


@dataclass(frozen=True)
class Person:
    subject: str  # the provider's own id for the person: stays the same when the email changes
    email: str


class SignInError(Exception):
    """`reason` is for the sign-in page (Login.tsx has the words), the message for the log."""

    def __init__(self, reason: Literal["failed", "refused", "unavailable"], message: str) -> None:
        super().__init__(message)
        self.reason = reason


async def begin() -> tuple[str, Attempt]:
    """The provider's address to send the browser to, and what `finish` needs when it comes back."""
    config = settings.sign_in()
    attempt = Attempt(*(secrets.token_urlsafe(32) for _ in range(3)))
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        endpoint = (await _discover(client, config.issuer))["authorization_endpoint"]
    challenge = urlsafe_b64encode(sha256(attempt.verifier.encode()).digest()).rstrip(b"=").decode()
    query = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": config.redirect_url,
        "scope": "openid email",
        "state": attempt.state,
        "nonce": attempt.nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(query)}", attempt


async def finish(attempt: Attempt, state: str, code: str) -> Person:
    """Who signed in, once everything the provider said checks out."""
    if not hmac.compare_digest(state.encode(), attempt.state.encode()):
        raise SignInError("failed", "the state is not the one this browser was sent with")
    config = settings.sign_in()
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        provider = await _discover(client, config.issuer)
        token = await _id_token(client, provider["token_endpoint"], config, code, attempt.verifier)
        keys = await _json(client, "GET", provider["jwks_uri"])
    claims = _checked(token, keys, config)
    if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), attempt.nonce.encode()):
        raise SignInError("failed", "the ID token has another sign-in's nonce")
    return _person(claims)


def allowed(email: str) -> bool:
    """OIDC_ALLOWED_DOMAIN, when set, is the exact domain: not its subdomains."""
    domain = settings.sign_in_domain()
    return not domain or email.rpartition("@")[2] == domain


async def _json(client: httpx.AsyncClient, method: str, url: str, **request: Any) -> dict[str, Any]:
    try:
        answer = await client.request(method, url, headers={"accept": "application/json"}, **request)
        if answer.is_client_error:  # a code used twice, a wrong secret: the provider says which
            raise SignInError("failed", f"{method} {url}: {answer.status_code} {answer.text[:300]!r}")
        answer.raise_for_status()
        body = answer.json()
    # The message never has what was sent: the code and the secret stay out of the log.
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        raise SignInError("unavailable", f"{method} {url}: {error!r}") from None
    if not isinstance(body, dict):
        raise SignInError("unavailable", f"{method} {url}: not a JSON object")
    return body


async def _discover(client: httpx.AsyncClient, issuer: str) -> dict[str, Any]:
    url = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    provider = await _json(client, "GET", url)
    if provider.get("issuer") != issuer:
        raise SignInError("unavailable", f"{url} is of issuer {provider.get('issuer')!r}, OIDC_ISSUER is {issuer!r}")
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(provider.get(name), str):
            raise SignInError("unavailable", f"{url} has no {name}")
    return provider


async def _id_token(client: httpx.AsyncClient, url: str, config: settings.SignIn, code: str, verifier: str) -> str:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.redirect_url,
        "code_verifier": verifier,
    }
    # client_secret_basic, what a provider expects unless told otherwise; both parts URL-encoded (RFC 6749, 2.3.1).
    secret = httpx.BasicAuth(quote(config.client_id, safe=""), quote(config.client_secret, safe=""))
    token = (await _json(client, "POST", url, data=form, auth=secret)).get("id_token")
    if not isinstance(token, str):
        raise SignInError("failed", "the provider answered without an ID token")
    return token


def _checked(token: str, keys: dict[str, Any], config: settings.SignIn) -> dict[str, Any]:
    """The ID token's claims, if the provider signed it, for this app, and it hasn't expired."""
    try:
        by_id = {key.key_id: key for key in jwt.PyJWKSet.from_dict(keys).keys}
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in by_id:
            raise SignInError("failed", f"the ID token is signed with key {kid!r}, which the provider doesn't list")
        claims = jwt.decode(
            token,
            by_id[kid],
            algorithms=ALGORITHMS,
            issuer=config.issuer,
            audience=config.client_id,
            leeway=CLOCK_SKEW_S,
            options={"require": ["iss", "sub", "aud", "exp", "iat"]},
        )
    except jwt.PyJWTError as error:
        raise SignInError("failed", f"the ID token doesn't check out: {error!r}") from None
    # A token for several apps names the one that asked for it.
    if claims.get("azp", config.client_id) != config.client_id:
        raise SignInError("failed", "the ID token was issued to another app")
    return claims


def _person(claims: dict[str, Any]) -> Person:
    subject, email = claims["sub"], claims.get("email")
    if not isinstance(email, str) or not email.strip() or claims.get("email_verified") is not True:
        raise SignInError("refused", f"the ID token of {subject!r} has no verified email (email, email_verified)")
    email = email.strip().lower()
    if not allowed(email):
        raise SignInError("refused", f"{email!r} is not of OIDC_ALLOWED_DOMAIN")
    return Person(subject, email)
