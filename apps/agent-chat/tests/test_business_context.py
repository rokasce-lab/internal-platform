import httpx
import pytest
from standins import World

API = "/business-context/api"


def test_without_a_session_nothing_reaches_the_service(visitor: httpx.Client, world: World) -> None:
    assert visitor.get(f"{API}/v1/products").status_code == 401
    assert world.service_requests == []


def test_the_service_gets_the_token_and_the_email_never_the_browsers_own_headers(
    ana: httpx.Client, world: World
) -> None:
    forged = {"authorization": "Bearer forged", "x-user-email": "boss@example.com", "accept": "application/json"}
    assert ana.get(f"{API}/v1/products/a%2Fb%20c?a=b&c=d%20e", headers=forged).status_code == 200
    [seen] = world.service_requests
    assert seen["url"] == "/service/v1/products/a%2Fb%20c?a=b&c=d%20e"
    headers = seen["headers"]
    assert headers["authorization"] == "Bearer platform-token"
    assert headers["x-user-email"] == "ana@example.com"
    assert headers["accept"] == "application/json"
    assert "cookie" not in headers


def test_an_upload_goes_through(ana: httpx.Client, world: World) -> None:
    archive = bytes(range(256)) * 20_000
    sent = ana.put(f"{API}/v1/products/acme", content=archive, headers={"content-type": "application/gzip"})
    assert sent.status_code == 200
    [seen] = world.service_requests
    assert (seen["method"], seen["body"] == archive, seen["headers"]["content-type"]) == (
        "PUT",
        True,
        "application/gzip",
    )


def test_only_the_services_v1_is_reachable(ana: httpx.Client, world: World) -> None:
    for path in (
        "health",
        "openapi.json",
        "v1",
        "v1/%2e%2e/health",
        "v1/a/%2e%2e/%2e%2e/health",
        "v1%2F..%2Fhealth",
        "/v1/x",
    ):
        assert ana.get(f"{API}/{path}").status_code == 404, path
    assert world.service_requests == []


def test_refusals_come_through_but_a_401_is_a_wrong_token_here(ana: httpx.Client, world: World) -> None:
    world.service = 403, {"set-cookie": "a=b"}
    refused = ana.get(f"{API}/v1/session")
    assert (refused.status_code, refused.json()) == (403, {"detail": "from the service"})
    assert "set-cookie" not in refused.headers
    world.service = 401, {}
    assert ana.get(f"{API}/v1/session").status_code == 502


def test_not_set_up_or_down(ana: httpx.Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUSINESS_CONTEXT_URL", "http://127.0.0.1:9")
    assert ana.get(f"{API}/v1/session").status_code == 502
    monkeypatch.setenv("BUSINESS_CONTEXT_TOKEN", "")
    assert ana.get(f"{API}/v1/session").status_code == 503
