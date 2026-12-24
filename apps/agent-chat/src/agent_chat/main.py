"""The app: sign-in, conversations and traces for the pages, the pages themselves, and the routers beside this file."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import (
    auth,
    business_context,
    chat,
    db,
    inventory,
    manifests,
    oidc,
    prompts,
    run_api,
    runs,
    settings,
    workflows,
)

log = logging.getLogger("uvicorn.error")

# Built by the root Dockerfile from apps/agent-chat-ui.
UI = Path(settings.optional("UI_DIR", "/app/ui"))

# Scripts only from this address; styles also inline (the pages' toasts, dialogs and trace bars use them).
SECURITY = {
    "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
}


class Headers:
    """Security headers on everything, and what a browser may keep."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY)
                # Vite names the assets by content, so they never change.
                asset = message["status"] == 200 and scope["path"].startswith("/assets/")
                headers.setdefault("cache-control", "public, max-age=31536000, immutable" if asset else "no-cache")
            await send(message)

        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    manifests.agents()  # a problem in an agent's file stops the server here
    if not settings.sign_in_emails() and not settings.sign_in_domain():
        log.warning("Nobody can sign in: neither OIDC_ALLOWED_EMAILS nor OIDC_ALLOWED_DOMAIN is set")
    workflows.resume_unfinished(run_api.may_still_run)
    yield
    await runs.close()


app = FastAPI(title="agent-chat", lifespan=lifespan, openapi_url=None, redirect_slashes=False)
app.add_middleware(Headers)
app.include_router(chat.router)
app.include_router(run_api.router)
app.include_router(business_context.router)

own_pages_only = Depends(auth.own_pages_only)


def _to_sign_in_page(error: oidc.SignInError, next: str) -> Response:
    """The page has the words for each reason, and the link to try again."""
    log.warning("Sign-in %s: %s", error.reason, error)
    return RedirectResponse(f"/login?{urlencode({'error': error.reason, 'next': next})}", 303)


@app.get("/api/login")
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


@app.get("/api/login/callback")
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


@app.post("/api/logout", dependencies=[own_pages_only])
async def logout() -> Response:
    response = JSONResponse({})
    response.delete_cookie(auth.COOKIE)
    return response


@app.get("/api/conversations")
async def conversations(user: auth.SignedIn, everyone: bool = False) -> dict[str, Any]:
    """Who is signed in and their conversations; for an admin who asks, everyone's (G22)."""
    owner = None if everyone and user.is_admin else user.email
    return {"email": user.email, "isAdmin": user.is_admin, "conversations": db.list_conversations(owner)}


def _visible(id: str, user: auth.User) -> dict[str, Any] | None:
    conversation = db.get_conversation(id)
    if conversation and not user.can_see(conversation["owner"]):
        raise HTTPException(404, "Not found.")
    return conversation


@app.get("/api/conversations/{id}")
async def conversation(id: str, user: auth.SignedIn) -> dict[str, Any]:
    """The messages: none yet for a new chat, which is stored with its first question."""
    # The page reconnects to a running turn. Asked first, as it may end while the messages are read.
    running = (run := runs.get(id)) is not None and not run.done
    return {"messages": (_visible(id, user) or {"messages": []})["messages"], "running": running}


@app.get("/api/conversations/{id}/trace")
async def trace(id: str, user: auth.SignedIn) -> dict[str, Any]:
    found = _visible(id, user)
    if not found:
        raise HTTPException(404, "Not found.")
    return {"owner": found["owner"], "title": found["title"], "turns": db.list_turns(id)}


@app.delete("/api/conversations/{id}", dependencies=[own_pages_only])
async def remove(id: str, user: auth.SignedIn) -> dict[str, Any]:
    """With its turns and traces (G23: no retention job, delete on demand)."""
    if _visible(id, user):
        if run := runs.get(id):
            run.stop()
        db.delete_conversation(id)
    return {}


async def _admin(user: auth.SignedIn) -> auth.User:
    """404 for everyone else, so that the page's existence isn't advertised."""
    if not user.is_admin:
        raise HTTPException(404, "Not found.")
    return user


Admin = Annotated[auth.User, Depends(_admin)]


async def _inventory_reader(user: auth.SignedIn) -> None:
    """Admins, and those who may read this and nothing else of the admins'."""
    if not user.is_admin and user.email not in settings.inventory_readers():
        raise HTTPException(404, "Not found.")


@app.get("/api/agents", dependencies=[Depends(_inventory_reader)])
async def list_agents() -> list[dict[str, Any]]:
    return inventory.listing()


class PromptChange(BaseModel):
    """A new text, or the number of an old version to restore, or neither: back to the default."""

    text: str | None = None
    note: str = ""
    restore: int | None = None


@app.get("/api/prompts")
async def list_prompts(user: Admin) -> list[dict[str, Any]]:
    return prompts.listing()


@app.post("/api/prompts/{key}", dependencies=[own_pages_only])
async def change_prompt(key: str, change: PromptChange, user: Admin) -> dict[str, str]:
    if key not in prompts.editable():
        raise HTTPException(404, "Not found.")
    try:
        if change.text is not None:
            return {"message": prompts.save(key, change.text, change.note, user.email)}
        if change.restore is not None:
            return {"message": prompts.restore(key, change.restore, user.email)}
        return {"message": prompts.reset(key, user.email)}
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@app.api_route("/login", methods=["GET", "HEAD"])
async def login_page(request: Request, next: str | None = None) -> Response:
    if auth.current_user(request):
        return RedirectResponse(auth.return_path(next), 303)
    return FileResponse(UI / "index.html")


@app.api_route("/", methods=["GET", "HEAD"])
@app.api_route("/c/{id}", methods=["GET", "HEAD"])
@app.api_route("/debug", methods=["GET", "HEAD"])
@app.api_route("/admin/prompts", methods=["GET", "HEAD"])
@app.api_route("/debug/{id}", methods=["GET", "HEAD"])
@app.api_route("/business-context", methods=["GET", "HEAD"])
@app.api_route("/business-context/", methods=["GET", "HEAD"])
async def page() -> FileResponse:
    """The pages are one app: it reads the address itself, and goes to /login when the API says 401."""
    return FileResponse(UI / "index.html")


app.mount("/assets", StaticFiles(directory=UI / "assets", check_dir=False))


def main() -> None:
    host, port = settings.optional("HOST", "0.0.0.0"), int(settings.optional("PORT", "3000"))
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=10)
