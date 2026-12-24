"""Asking the orchestrator: from the chat page (a stream) and from other programs (the tool API)."""

import asyncio
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ..core import db, settings
from ..core.messages import STREAM_HEADERS, Answer, Chunk, text_of, user_message
from ..core.tracer import Tracer, error_text
from ..identity import auth
from ..run import runs
from ..run.agents import run_turn

router = APIRouter()

AGENT_WAIT_S = 10.0  # the proxy cuts requests at ~15 s


class Part(BaseModel):
    type: str
    text: str = ""


class UserMessage(BaseModel):
    id: str
    role: Literal["user"]
    parts: list[Part]


class Question(BaseModel):
    id: str = Field(min_length=1)
    message: UserMessage


def _watch(run: runs.ChatRun) -> StreamingResponse:
    return StreamingResponse(run.watch(), media_type="text/event-stream", headers=STREAM_HEADERS)


@router.post("/api/chat", dependencies=[Depends(auth.own_pages_only)])
async def chat(body: Question, user: auth.SignedIn) -> StreamingResponse:
    """The page sends only the newest message; the history is here. The turn outlives this request (runs.py)."""
    question = text_of(body.message.model_dump())
    if not question:
        raise HTTPException(400, "The message has no text.")
    conversation = db.get_conversation(body.id)
    if conversation and not user.can_see(conversation["owner"]):
        raise HTTPException(404, "Not found.")
    if conversation and conversation["owner"] != user.email:
        raise HTTPException(403, "Only the owner of a conversation can ask in it.")
    if (last := runs.get(body.id)) and not last.over:
        raise HTTPException(409, "A turn is already running in this conversation.")
    if not conversation:
        db.create_conversation(body.id, user.email, question)
    messages = [*(conversation or {"messages": []})["messages"], user_message(question, body.message.id)]
    db.save_messages(body.id, messages)
    run = runs.ChatRun(Tracer(body.id, user.email, "ui", question, user.subject))

    async def turn() -> None:
        answer = Answer()

        def emit(chunk: Chunk) -> None:
            answer.add(chunk)
            run.send(chunk)

        # The turn's id links the message to its trace in the debug panel.
        emit({"type": "start", "messageId": answer.message["id"], "messageMetadata": {"turnId": run.tracer.turn_id}})
        try:
            await run_turn(run.tracer, messages, user, emit)
            emit({"type": "finish"})
        except asyncio.CancelledError:
            emit({"type": "abort"})
            raise
        except Exception as error:
            emit({"type": "error", "errorText": error_text(error)})
        finally:  # stopped or failed, what was shown is kept
            if answer.parts:
                db.save_answer(body.id, body.message.id, answer.message)

    run.start(turn())
    return _watch(run)


def _run_of(id: str, user: auth.User) -> runs.ChatRun | None:
    conversation = db.get_conversation(id)
    if not conversation or not user.can_see(conversation["owner"]):
        raise HTTPException(404, "Not found.")
    return runs.get(id)


@router.get("/api/chat/{id}/stream")
async def reconnect(id: str, user: auth.SignedIn) -> Response:
    """The conversation's turn again, from its start. 204 when there is no current or recently finished one."""
    run = _run_of(id, user)
    return _watch(run) if run else Response(status_code=204)


@router.post("/api/chat/{id}/stop", dependencies=[Depends(auth.own_pages_only)])
async def stop(id: str, user: auth.SignedIn) -> Response:
    """The Stop button. Closing the connection doesn't stop a turn, so this does."""
    if run := _run_of(id, user):
        run.stop()
    return Response(status_code=204)


@router.post("/api/agent")
async def agent(request: Request) -> JSONResponse:
    """Tool API (decisions G19, G30, G33): the whole platform as one callable tool.

      POST /api/agent
      Authorization: Bearer <API key from API_KEYS>
      { "message": "...", "conversationId": "optional, to continue" }

    A proxy in front of the vibe environment cuts requests at ~15 s, so the run goes on on the server and this waits at
    most AGENT_WAIT_S for it:

      200 { "status": "done",    "answer": "...", runId, conversationId, traceUrl }
      200 { "status": "error",   "error": "...",  runId, conversationId, traceUrl }
      202 { "status": "running", "pollUrl": "...", runId, conversationId, traceUrl }

    On 202, GET pollUrl (same key) every few seconds until the status isn't "running"; it answers in the same shapes.
    Each call is traced like a chat turn, under owner "api:<key name>"; the run id is the trace's turn id. Its agents call
    the MCP gateway with the API key's own gateway key (API_GATEWAY_KEYS). Without one, a run that needs an agent ends
    with an error.
    """
    caller = auth.api_caller(request)
    if not caller:
        return JSONResponse({"error": "invalid or missing API key"}, 401)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "body must be JSON"}, 400)
    fields: dict[str, Any] = body if isinstance(body, dict) else {}
    question = fields.get("message")
    if not isinstance(question, str) or not question.strip():
        return JSONResponse({"error": '"message" is required'}, 400)
    question = question.strip()

    owner = caller.owner
    asked = fields.get("conversationId")
    id = asked if isinstance(asked, str) and asked else str(uuid4())
    conversation = db.get_conversation(id)
    if conversation and conversation["owner"] != owner:
        return JSONResponse({"error": "conversation not found"}, 404)
    if not conversation:
        db.create_conversation(id, owner, question)
    messages = [*(conversation or {"messages": []})["messages"], user_message(question)]
    db.save_messages(id, messages)
    tracer = Tracer(id, owner, "api", question)

    async def turn() -> None:
        try:
            text = await run_turn(tracer, messages, caller)
        except Exception:
            return  # the trace has the error, and _outcome reads it there
        answer = Answer()
        answer.message |= {"metadata": {"turnId": tracer.turn_id}, "parts": [{"type": "text", "text": text}]}
        db.save_answer(id, messages[-1]["id"], answer.message)

    await asyncio.wait({runs.in_background(turn())}, timeout=AGENT_WAIT_S)
    return _outcome(tracer.turn_id, owner)


@router.get("/api/agent/runs/{id}")
async def agent_run(id: str, request: Request) -> JSONResponse:
    """Polls a run started by POST /api/agent."""
    caller = auth.api_caller(request)
    if not caller:
        return JSONResponse({"error": "invalid or missing API key"}, 401)
    return _outcome(id, caller.owner)


def _outcome(run_id: str, owner: str) -> JSONResponse:
    """The tool API's answer for a run, read from its trace."""
    turn = db.get_turn(run_id)
    if not turn or turn["owner"] != owner:
        return JSONResponse({"error": "run not found"}, 404)
    app_url = settings.optional("APP_URL", "https://internal-platform.internal.example").rstrip("/")
    links = {
        "runId": run_id,
        "conversationId": turn["conversationId"],
        "traceUrl": f"{app_url}/debug/{turn['conversationId']}#turn-{run_id}",
    }
    match turn["status"]:
        case "running":
            return JSONResponse({"status": "running", **links, "pollUrl": f"{app_url}/api/agent/runs/{run_id}"}, 202)
        case "error":
            return JSONResponse({"status": "error", **links, "error": turn["error"]})
    return JSONResponse({"status": "done", **links, "answer": turn["answer"] or ""})
