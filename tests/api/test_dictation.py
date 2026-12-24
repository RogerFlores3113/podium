"""Dictation over HTTP: a recording goes in, its words come out."""

import pytest

from app.models import Connection
from app.providers.base import ModelInfo, ProviderError, Recording, WrittenDown
from app.services import media

SPOKEN = b"OggS spoken"


class Listener:
    """Stands in for every adapter."""

    def __init__(self):
        self.answer = WrittenDown("Water the beans tomorrow.")
        self.heard = []

    async def transcribe(self, _http, _target, model, recording):
        self.heard.append((model, recording))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def listener(monkeypatch) -> Listener:
    listener = Listener()
    monkeypatch.setattr(media, "adapter_for", lambda _protocol: listener)
    return listener


@pytest.fixture
async def chosen(runtime, client):
    """There is a model for dictation."""
    row = Connection(user_id="local", name="Ears", preset="custom", protocol="openai-chat", base_url="http://ears")
    row.models = [ModelInfo(id="listen-1", kind="transcription").model_dump(mode="json", exclude_none=True)]
    async with runtime.db.write() as session:
        session.add(row)
    model = {"connection_id": str(row.id), "model_id": "listen-1"}
    assert (await client.patch("/api/settings", json={"transcription_model": model})).status_code == 200


def say(client, data=SPOKEN, mime="audio/webm;codecs=opus"):
    return client.post("/api/dictation", content=data, headers={"Content-Type": mime} if mime else {})


async def problem_of(answer, status=422) -> tuple[str, str]:
    assert answer.status_code == status, answer.text
    problem = answer.json()["error"]
    return problem["kind"], problem["message"]


async def test_a_recording_comes_back_as_words(client, listener, chosen):
    answer = await say(client)
    assert (answer.status_code, answer.json()) == (200, {"text": "Water the beans tomorrow."})
    assert listener.heard == [("listen-1", Recording(SPOKEN, "audio/webm"))]


async def test_nothing_is_said_where_nobody_spoke(client, listener, chosen):
    listener.answer = WrittenDown("")
    assert (await say(client)).json() == {"text": ""}


async def test_without_a_model_the_answer_says_where_to_choose_one(client, listener):
    kind, message = await problem_of(await say(client))
    assert (kind, message) == ("no_model", "No model is chosen for dictation. Choose one under Models.")
    assert listener.heard == []


@pytest.mark.parametrize("mime", ["text/plain", "video/webm", "audio", "audio/", ""])
async def test_only_recordings_are_taken(client, listener, chosen, mime):
    assert await problem_of(await say(client, mime=mime)) == ("invalid", "This is not a recording.")
    assert listener.heard == []


async def test_an_empty_recording_does_not_go_out(client, listener, chosen):
    assert await problem_of(await say(client, b"")) == ("invalid", "Nothing was recorded.")
    assert listener.heard == []


async def test_a_recording_can_be_too_large(client, listener, chosen, monkeypatch):
    monkeypatch.setattr("app.api.dictation.LARGEST", len(SPOKEN))
    assert (await say(client)).status_code == 200
    kind, message = await problem_of(await say(client, SPOKEN + b"!"), 413)
    assert (kind, message) == ("too_large", "This recording is too long. Say it in shorter parts.")


async def test_what_the_provider_refused_is_said(client, listener, chosen):
    listener.answer = ProviderError("auth", "Ears did not accept the key.")
    assert await problem_of(await say(client)) == ("auth", "Ears did not accept the key.")


async def test_a_visitor_cannot_dictate(visitor):
    assert (await say(visitor)).status_code == 401
