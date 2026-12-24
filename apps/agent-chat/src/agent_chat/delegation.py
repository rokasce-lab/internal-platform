"""Tells the MCP gateway which person an agent works for: a short-lived assertion (a JWT) signed by this platform, sent
as the bearer credential in place of the agent's service account key (settings.names_the_person).

What the assertion says is only in `_mint`, to be agreed with the gateway's owners. Whoever has the signing key can name
any person: neither the key nor an assertion may reach a log, a trace or an error message.
"""

import time
from collections.abc import Generator
from uuid import uuid4

import httpx2
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, EllipticCurvePrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from . import settings
from .oidc import Person

LIFETIME_S = 5 * 60  # the longest the gateway is to accept
RENEW_S = 60  # a request sent with less than this left gets a new assertion

clock = time.time


class Assertion(httpx2.Auth):
    """One agent run's credential for the gateway, for one person and turn: signs each request with an assertion, and
    makes a new one when the last is about to expire. Making this raises when the assertion's settings are wrong."""

    def __init__(self, person: Person, agent_id: str, run_id: str) -> None:
        self._about = (person, agent_id, run_id)
        self._renew()

    def _renew(self) -> None:
        now = int(clock())
        self._token, self._renew_at = _mint(*self._about, now), now + LIFETIME_S - RENEW_S

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        if clock() >= self._renew_at:
            self._renew()
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


def _mint(person: Person, agent_id: str, run_id: str, now: int) -> str:
    config = settings.assertion()
    key, algorithm = _signing_key(config.key)
    claims = {
        "iss": config.issuer,
        "sub": person.subject,
        "email": person.email,
        "aud": config.audience,
        "iat": now,
        "exp": now + LIFETIME_S,
        "jti": str(uuid4()),
        "act": {"client_id": config.issuer, "sub": agent_id},  # who acts for the person (RFC 8693, 4.1)
        "run_id": run_id,
    }
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": config.key_id})


def _signing_key(pem: str) -> tuple[EllipticCurvePrivateKey | RSAPrivateKey, str]:
    """The key and the algorithm it signs with."""
    try:
        key = load_pem_private_key(pem.encode(), password=None)
    except (
        ValueError,
        TypeError,
        UnsupportedAlgorithm,
    ):  # whatever the library says about the text stays out of the trace
        raise RuntimeError("MCP_ASSERTION_KEY is not an unencrypted PEM private key.") from None
    match key:
        case EllipticCurvePrivateKey(curve=SECP256R1()):
            return key, "ES256"
        case RSAPrivateKey(key_size=size) if size >= 2048:
            return key, "RS256"
    raise RuntimeError("MCP_ASSERTION_KEY must be a P-256 key (ES256) or an RSA key of at least 2048 bits (RS256).")
