"""Signing in at the provider and out again: the addresses the browser is sent through."""

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from ..identity import auth, oidc

log = logging.getLogger("uvicorn.error")
router = APIRouter()

own_pages_only = Depends(auth.own_pages_only)


def _to_sign_in_page(error: oidc.SignInError, next: str) -> Response:
    """The page has the words for each reason, and the link to try again."""
    log.warning("Sign-in %s: %s", error.reason, error)
    return RedirectResponse(f"/login?{urlencode({'error': error.reason, 'next': next})}", 303)


@router.get("/api/login")
async def login(request: Request, next: str | None = None) -> Response:
    """Off to the provider, which sends the browser back to the callback."""
    target = auth.return_path(next)
    try:
        address, attempt = await oidc.begin()
    except oidc.SignInError as error:
        return _to_sign_in_page(error, target)
    response = RedirectResponse(address, 303)
    auth.start_attempt(request, response, attempt, target)
    return response


@router.get("/api/login/callback")
async def login_callback(request: Request, state: str = "", code: str = "", error: str = "") -> Response:
    """OIDC_REDIRECT_URL: the provider's answer, good once and only in the browser that asked. An answer to another
    sign-in, such as an older tab's, leaves the one under way as it is."""
    attempt, target = auth.current_attempt(request) or (None, "/")
    if not attempt or not attempt.answered_by(state):
        problem = oidc.SignInError("failed", "not the sign-in this browser has under way, or it took too long")
        return _to_sign_in_page(problem, target)
    try:
        if error or not code:
            reason = "refused" if error == "access_denied" else "failed"
            raise oidc.SignInError(reason, f"the provider answered error={error!r}")
        person = await oidc.finish(attempt, code)
        response = RedirectResponse(target, 303)
        auth.start_session(request, response, person)
    except oidc.SignInError as problem:
        response = _to_sign_in_page(problem, target)
    auth.end_attempt(response)
    return response


@router.post("/api/logout", dependencies=[own_pages_only])
async def logout() -> Response:
    response = JSONResponse({})
    response.delete_cookie(auth.COOKIE)
    return response
