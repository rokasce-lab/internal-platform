"""Conversations and their traces, for the chat page and the debug panel."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ..core import db
from ..identity import auth
from ..run import runs

router = APIRouter()

own_pages_only = Depends(auth.own_pages_only)


@router.get("/api/conversations")
async def conversations(user: auth.SignedIn, everyone: bool = False) -> dict[str, Any]:
    """Who is signed in and their conversations; for an admin who asks, everyone's (G22)."""
    owner = None if everyone and user.is_admin else user.email
    return {"email": user.email, "isAdmin": user.is_admin, "conversations": db.list_conversations(owner)}


def _visible(id: str, user: auth.User) -> dict[str, Any] | None:
    conversation = db.get_conversation(id)
    if conversation and not user.can_see(conversation["owner"]):
        raise HTTPException(404, "Not found.")
    return conversation


@router.get("/api/conversations/{id}")
async def conversation(id: str, user: auth.SignedIn) -> dict[str, Any]:
    """The messages: none yet for a new chat, which is stored with its first question."""
    # The page reconnects to a running turn. Asked first, as it may end while the messages are read.
    running = (run := runs.get(id)) is not None and not run.done
    return {"messages": (_visible(id, user) or {"messages": []})["messages"], "running": running}


@router.get("/api/conversations/{id}/trace")
async def trace(id: str, user: auth.SignedIn) -> dict[str, Any]:
    found = _visible(id, user)
    if not found:
        raise HTTPException(404, "Not found.")
    return {"owner": found["owner"], "title": found["title"], "turns": db.list_turns(id)}


@router.delete("/api/conversations/{id}", dependencies=[own_pages_only])
async def remove(id: str, user: auth.SignedIn) -> dict[str, Any]:
    """With its turns and traces (G23: no retention job, delete on demand)."""
    if _visible(id, user):
        if run := runs.get(id):
            run.stop()
        db.delete_conversation(id)
    return {}
