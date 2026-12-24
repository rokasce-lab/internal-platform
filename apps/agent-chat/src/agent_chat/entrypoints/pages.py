"""The pages' files: one app, built from apps/agent-chat-ui."""

from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, RedirectResponse

from ..core import settings
from ..identity import auth

router = APIRouter()

# Built by the root Dockerfile from apps/agent-chat-ui.
UI = Path(settings.optional("UI_DIR", "/app/ui"))


@router.api_route("/login", methods=["GET", "HEAD"])
async def login_page(request: Request, next: str | None = None) -> Response:
    if auth.current_user(request):
        return RedirectResponse(auth.return_path(next), 303)
    return FileResponse(UI / "index.html")


@router.api_route("/", methods=["GET", "HEAD"])
@router.api_route("/c/{id}", methods=["GET", "HEAD"])
@router.api_route("/debug", methods=["GET", "HEAD"])
@router.api_route("/admin/prompts", methods=["GET", "HEAD"])
@router.api_route("/debug/{id}", methods=["GET", "HEAD"])
@router.api_route("/business-context", methods=["GET", "HEAD"])
@router.api_route("/business-context/", methods=["GET", "HEAD"])
async def page() -> FileResponse:
    """The pages are one app: it reads the address itself, and goes to /login when the API says 401."""
    return FileResponse(UI / "index.html")
