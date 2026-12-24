"""The business-context page's API (apps/agent-chat-ui, src/business-context): passed on to
business-context-service at BUSINESS_CONTEXT_URL.

This app says who is asking (its own sign-in): the service trusts X-User-Email because it comes with
BUSINESS_CONTEXT_TOKEN, and decides what that person may do. Nothing else of the browser's goes there: no cookies, no
Authorization.
"""

import logging
from urllib.parse import quote, unquote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from ..core import settings
from ..identity import auth

log = logging.getLogger("uvicorn.error")
router = APIRouter()

PREFIX = "/business-context/api/"
SENT = ("accept", "content-type")
RETURNED = ("content-type", "cache-control")


def _path(request: Request) -> str:
    """Only the API: v1/ and what is under it, never the service's /health (every product's build state, no sign-in)
    or its docs. Read from the raw path, so an encoded slash stays inside its name."""
    raw = request.scope["raw_path"].decode("ascii").partition("?")[0]
    parts = [unquote(part) for part in raw.removeprefix(PREFIX).split("/")]
    if parts[0] != "v1" or len(parts) < 2 or any(part in (".", "..") for part in parts):
        raise HTTPException(404, "Not found.")
    return "/".join(quote(part, safe="") for part in parts)


@router.api_route(PREFIX + "{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def pass_on(request: Request, user: auth.SignedIn, _: None = Depends(auth.own_pages_only)) -> StreamingResponse:
    service, token = settings.optional("BUSINESS_CONTEXT_URL").rstrip("/"), settings.optional("BUSINESS_CONTEXT_TOKEN")
    if not service or not token:
        raise HTTPException(503, "BUSINESS_CONTEXT_URL and BUSINESS_CONTEXT_TOKEN must be set.")
    url = httpx.URL(f"{service}/{_path(request)}", query=request.scope["query_string"] or None)
    headers = [(b"authorization", f"Bearer {token}".encode()), (b"x-user-email", user.email.encode())]
    headers += [(name.encode(), request.headers[name].encode("latin-1")) for name in SENT if name in request.headers]

    client = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))
    try:
        # The body is streamed: an upload can be large.
        body = None if request.method == "GET" else request.stream()
        answer = await client.send(
            client.build_request(request.method, url, headers=headers, content=body), stream=True
        )
    except httpx.HTTPError as error:
        await client.aclose()
        log.error("business-context-service unreachable: %r", error)
        raise HTTPException(502, "Can't reach business-context-service.") from None
    except BaseException:
        await client.aclose()
        raise
    # The person is signed in, so a 401 is about our token. Passed on, it would send the page to /login and back forever.
    if answer.status_code == 401:
        await client.aclose()
        log.error("business-context-service refused BUSINESS_CONTEXT_TOKEN: is it the service's PLATFORM_TOKEN?")
        raise HTTPException(502, "business-context-service refused this app’s token.")
    returned = {name: answer.headers[name] for name in RETURNED if name in answer.headers}
    return StreamingResponse(
        answer.aiter_bytes(), answer.status_code, returned, background=BackgroundTask(client.aclose)
    )
