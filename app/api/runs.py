"""Sending messages and following the replies."""

import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, RootModel

from app.api.deps import App, Me
from app.runs.manager import Decision, NewRun, Run
from app.runs.parts import Frame

router = APIRouter(prefix="/runs", tags=["runs"])


class FrameOut(RootModel[Frame]):
    """The JSON after `data: ` in each event."""


STREAM = {200: {"model": FrameOut, "content": {"text/event-stream": {}}}}
HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}  # the second one is for nginx


class RunOut(BaseModel):
    id: uuid.UUID
    chat_id: uuid.UUID
    waiting: bool  # for the person to allow a tool


class Answer(BaseModel):
    message_id: uuid.UUID
    index: int  # of the tool part in the message
    decision: Decision


def _follow(run: Run) -> StreamingResponse:
    return StreamingResponse(run.feed.watch(), media_type="text/event-stream", headers=HEADERS)


@router.post("", responses=STREAM, response_class=StreamingResponse)
async def start(body: NewRun, app: App, me: Me) -> StreamingResponse:
    """Closing the connection does not stop the replies. Only /stop does."""
    return _follow(await app.runs.start(me, body))


@router.get("")
async def active(app: App, me: Me) -> list[RunOut]:
    return [RunOut(id=run.id, chat_id=run.chat.id, waiting=run.waiting) for run in app.runs.active(me)]


@router.get("/{run_id}/events", responses=STREAM, response_class=StreamingResponse)
async def follow(run_id: uuid.UUID, app: App, me: Me) -> StreamingResponse:
    """Everything so far, then what follows. 404 when the run is over: the chat has the result."""
    return _follow(app.runs.get(me, run_id))


@router.post("/{run_id}/stop", status_code=204)
async def stop(run_id: uuid.UUID, app: App, me: Me) -> None:
    app.runs.get(me, run_id).stop()


@router.post("/{run_id}/answer", status_code=204)
async def answer(run_id: uuid.UUID, body: Answer, app: App, me: Me) -> None:
    """Allow or decline a tool call that waits for the person."""
    await app.runs.get(me, run_id).answer(body.message_id, body.index, body.decision)
