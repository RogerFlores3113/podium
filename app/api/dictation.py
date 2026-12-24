"""Dictation: a recording goes in, its words come out. Nothing of it is kept."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import App, Me
from app.errors import Problem, invalid
from app.providers.base import Recording
from app.services import media, user_settings

router = APIRouter(tags=["dictation"])

LARGEST = 25_000_000  # bytes. More than ten minutes in any format, and as much as OpenAI takes

_RECORDING = {
    "requestBody": {"required": True, "content": {"audio/*": {"schema": {"type": "string", "format": "binary"}}}}
}


class WordsOut(BaseModel):
    text: str  # empty when nobody spoke


@router.post("/dictation", openapi_extra=_RECORDING)
async def write_down(request: Request, app: App, me: Me) -> WordsOut:
    """The body is the recording itself, in a format that the chosen model can read."""
    recording = Recording(await _body(request), _mime(request))
    if not recording.data:
        raise invalid("Nothing was recorded.")
    async with app.db.read() as session:
        chosen = (await user_settings.load(session, me.user_id)).transcription_model
    if chosen is None:
        raise Problem(422, "no_model", "No model is chosen for dictation. Choose one under Models.")
    return WordsOut(text=await media.write_down(app, me, chosen, recording))


async def _body(request: Request) -> bytes:
    data, size = bytearray(), 0
    async for piece in request.stream():
        size += len(piece)
        if size <= LARGEST:
            data += piece
    if size > LARGEST:  # only now, because browsers show no answer before they have sent everything
        raise Problem(413, "too_large", "This recording is too long. Say it in shorter parts.")
    return bytes(data)


def _mime(request: Request) -> str:
    """Browsers add how the sound is packed: "audio/webm;codecs=opus"."""
    mime = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    kind, _, form = mime.partition("/")
    if kind != "audio" or not form:
        raise invalid("This is not a recording.", f"content-type: {mime or 'missing'}")
    return mime
