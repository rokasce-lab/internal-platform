"""Reading and deleting the run records, and starting a workflow by hand or from a program, which can then read its
own runs."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..core import db, settings
from ..identity import auth, oidc
from ..run import workflows
from ..run.workflows import RunsAs

router = APIRouter()

Kind = Literal["chat", "workflow"]
Status = Literal["queued", "running", "succeeded", "failed", "cancelled"]


@router.get("/api/runs")
async def list_runs(user: auth.SignedIn, kind: Kind | None = None, status: Status | None = None) -> dict[str, Any]:
    """The newest 200: everyone's for an admin, else the person's own."""
    return {"runs": db.list_runs(kind, status, None if user.is_admin else user.email)}


async def _reader(request: Request) -> auth.User | auth.ApiCaller:
    """A signed-in person, or a program with an API key: a wrong key is refused whatever the session."""
    if "authorization" in request.headers:
        if caller := auth.api_caller(request):
            return caller
        raise HTTPException(401, "Invalid API key.")
    if user := auth.current_user(request):
        return user
    raise HTTPException(401, "Not signed in.")


@router.get("/api/runs/{id}")
async def read_run(id: str, reader: Annotated[auth.User | auth.ApiCaller, Depends(_reader)]) -> dict[str, Any]:
    """With its parameters and every attempt at its steps. A chat turn has no steps: its trace has the details.
    A person reads their own runs and an admin everyone's. A program reads the runs that ran as its API key, which is
    how it gets the result of a workflow it started."""
    run = db.get_run(id)
    if isinstance(reader, auth.ApiCaller):
        may = run and (run["runsAsKind"], run["runsAs"]) == ("api_key", reader.name)
    else:
        may = run and (reader.is_admin or (run["runsAsKind"], run["runsAs"]) == ("person", reader.email))
    if not run or not may:
        raise HTTPException(404, "Not found.")
    return run


@router.delete("/api/runs/{id}", dependencies=[Depends(auth.own_pages_only)])
async def delete_run(id: str, user: auth.Admin) -> dict[str, Any]:
    """A workflow run that is over, with its steps (G23). A chat turn's run is deleted with its conversation."""
    run = db.get_run(id)
    if not run or run["kind"] != "workflow":
        raise HTTPException(404, "Not found.")
    if run["status"] in ("queued", "running"):
        raise HTTPException(409, "This run isn't over yet.")
    db.delete_run(id)
    return {}


async def _starter(request: Request) -> RunsAs:
    """A program with an API key, or an admin on one of the app's own pages. For anyone else signed in there is nothing
    here."""
    if "authorization" in request.headers:
        if caller := auth.api_caller(request):
            return RunsAs("api_key", caller.name)
        raise HTTPException(401, "Invalid API key.")
    user = auth.current_user(request)
    if not user:
        raise HTTPException(401, "Not signed in.")
    if not user.is_admin:
        raise HTTPException(404, "Not found.")
    await auth.own_pages_only(request)
    return RunsAs("person", user.email, user.subject)


class NewRun(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt idempotency key must not start a second run

    parameters: dict[str, Any] = {}
    idempotencyKey: str | None = Field(None, min_length=1, max_length=200)


@router.post("/api/workflows/{name}/runs", status_code=202)
async def start_workflow(
    name: str, asked: NewRun, runs_as: Annotated[RunsAs, Depends(_starter)], response: Response
) -> dict[str, Any]:
    """202 with the new run's id. 200 when this caller has used the idempotency key for this workflow before: then with
    that run's id and how far it is now."""
    trigger = "api" if runs_as.kind == "api_key" else "manual"
    try:
        run, new = workflows.start(name, asked.parameters, runs_as, trigger, asked.idempotencyKey)
    except workflows.UnknownWorkflow:
        raise HTTPException(404, "Not found.") from None
    except workflows.GiveUp as error:  # the parameters
        raise HTTPException(400, str(error)) from None
    if not new:
        response.status_code = 200
    return {"runId": run["id"], "status": run["status"]}


def may_still_run(runs_as: RunsAs) -> bool:
    """Whether they still have the access they started a workflow with: asked before resuming one of theirs."""
    if runs_as.kind == "person":
        return oidc.allowed(runs_as.name) and auth.is_admin(runs_as.name)
    return runs_as.name in settings.pairs("API_KEYS")
