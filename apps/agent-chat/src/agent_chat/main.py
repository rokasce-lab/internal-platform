"""The app, put together: its security headers, what happens when the server starts and stops, and the routers of
entrypoints/ and context/."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .context import business_context
from .core import settings
from .entrypoints import admin, chat, conversations, pages, run_api, sign_in
from .run import manifests, runs, scheduler, use_cases, workflows

log = logging.getLogger("uvicorn.error")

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
    use_cases.load()  # one that can't be imported stops the server here
    workflows.resume_unfinished(run_api.may_still_run)
    scheduler.start()  # unless SCHEDULER is off; a value that is neither on nor off stops the server here
    yield
    await runs.close()


app = FastAPI(title="agent-chat", lifespan=lifespan, openapi_url=None, redirect_slashes=False)
app.add_middleware(Headers)
app.include_router(chat.router)
app.include_router(run_api.router)
app.include_router(business_context.router)
app.include_router(sign_in.router)
app.include_router(conversations.router)
app.include_router(admin.router)
app.include_router(pages.router)

app.mount("/assets", StaticFiles(directory=pages.UI / "assets", check_dir=False))


def main() -> None:
    host, port = settings.optional("HOST", "0.0.0.0"), int(settings.optional("PORT", "3000"))
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=10)
