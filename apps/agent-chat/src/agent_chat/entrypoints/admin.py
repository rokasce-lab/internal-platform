"""For admins: the lists of agents and of workflows that Security reviews, and the prompts edited at /admin/prompts."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core import settings
from ..identity import auth
from ..run import inventory, prompts

router = APIRouter()

own_pages_only = Depends(auth.own_pages_only)


async def _inventory_reader(user: auth.SignedIn) -> None:
    """Admins, and those who may read this and nothing else of the admins'."""
    if not user.is_admin and user.email not in settings.inventory_readers():
        raise HTTPException(404, "Not found.")


@router.get("/api/agents", dependencies=[Depends(_inventory_reader)])
async def list_agents() -> list[dict[str, Any]]:
    return inventory.listing()


@router.get("/api/workflows", dependencies=[Depends(_inventory_reader)])
async def list_workflows(user: auth.SignedIn) -> list[dict[str, Any]]:
    return inventory.workflows(with_people=user.is_admin)


class PromptChange(BaseModel):
    """A new text, or the number of an old version to restore, or neither: back to the default."""

    text: str | None = None
    note: str = ""
    restore: int | None = None


@router.get("/api/prompts")
async def list_prompts(user: auth.Admin) -> list[dict[str, Any]]:
    return prompts.listing()


@router.post("/api/prompts/{key}", dependencies=[own_pages_only])
async def change_prompt(key: str, change: PromptChange, user: auth.Admin) -> dict[str, str]:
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
