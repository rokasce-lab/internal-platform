"""Reading and deleting the run records, and starting a workflow by hand or from a program, which can then read the
runs that it started."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..core import db, settings
from ..identity import auth, oidc
from ..run import workflows
from ..run.workflows import StartedBy

router = APIRouter()

Kind = Literal["chat", "workflow"]
Status = Literal["queued", "running", "succeeded", "failed", "cancelled"]
Trigger = Literal["chat", "api", "manual", "schedule"]


@router.get("/api/runs")
async def list_runs(
    user: auth.SignedIn, kind: Kind | None = None, status: Status | None = None, trigger: Trigger | None = None
) -> dict[str, Any]:
    """The newest 200: everyone's for an admin, else those that the person started. So the runs that a schedule
    started are an admin's to list: `trigger=schedule`, with `status=failed` for those that need someone."""
    return {"runs": db.list_runs(kind, status, None if user.is_admin else user.email, trigger)}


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
async def read_run(
    id: str, reader: Annotated[auth.User | auth.ApiCaller, Depends(_reader)], trace: bool = False
) -> dict[str, Any]:
    """With its parameters and every attempt at its steps; with `trace`, each attempt also has its `spans`: the model
    and gateway tool calls it made, with what was sent and what came back. A chat turn has no steps: its conversation's
    trace has the details.
    A person reads the runs that they started and an admin everyone's. A program reads the runs that its API key
    started, which is how it gets the result of a workflow, also of one that runs as a service identity, but not their
    trace: the spans have the use case's prompts and the tools' raw results, which are for admins and the person who
    started the run."""
    if trace and isinstance(reader, auth.ApiCaller):
        raise HTTPException(403, "A program reads a run without its trace: leave out `trace`.")
    run = db.get_run(id, spans=trace)
    if isinstance(reader, auth.ApiCaller):
        may = run and (run["startedByKind"], run["startedBy"]) == ("api_key", reader.name)
    else:
        may = run and (reader.is_admin or (run["startedByKind"], run["startedBy"]) == ("person", reader.email))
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


async def _starter(request: Request) -> StartedBy:
    """A program with an API key, or a person on one of the app's own pages. Which workflows there are for them is the
    workflow's to say (Workflow.open_to)."""
    if "authorization" in request.headers:
        if caller := auth.api_caller(request):
            return StartedBy("api_key", caller.name)
        raise HTTPException(401, "Invalid API key.")
    user = auth.current_user(request)
    if not user:
        raise HTTPException(401, "Not signed in.")
    await auth.own_pages_only(request)
    return StartedBy("person", user.email, user.subject)


class NewRun(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt idempotency key must not start a second run

    parameters: dict[str, Any] = {}
    idempotencyKey: str | None = Field(None, min_length=1, max_length=200)


@router.post("/api/workflows/{name}/runs", status_code=202)
async def start_workflow(
    name: str, asked: NewRun, started_by: Annotated[StartedBy, Depends(_starter)], response: Response
) -> dict[str, Any]:
    """202 with the new run's id. 200 when this caller has used the idempotency key for this workflow before: then with
    that run's id and how far it is now. 404 for a workflow that isn't there for this caller."""
    trigger = "api" if started_by.kind == "api_key" else "manual"
    try:
        run, new = workflows.start(name, asked.parameters, started_by, trigger, asked.idempotencyKey)
    except workflows.UnknownWorkflow:
        raise HTTPException(404, "Not found.") from None
    except workflows.GiveUp as error:  # the parameters
        raise HTTPException(400, str(error)) from None
    if not new:
        response.status_code = 200
    return {"runId": run["id"], "status": run["status"]}


def may_still_run(started_by: StartedBy) -> bool:
    """Whether they could still come in to start a workflow: asked before resuming a run that they started. Whether
    the workflow is still open to them is asked there too (Workflow.open_to), which is all there is to ask of a
    schedule: it comes in through no door of this layer."""
    if started_by.kind == "schedule":
        return True
    if started_by.kind == "person":
        return oidc.allowed(started_by.name)
    return started_by.name in settings.pairs("API_KEYS")
