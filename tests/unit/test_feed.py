"""How a reply travels to the browsers that watch it."""

import asyncio
import json
import time

from app.db import new_id
from app.runs import feed as feeds
from app.runs.feed import Feed

ID = new_id()


def a_feed(**state) -> Feed:
    return Feed(lambda: {"type": "snapshot", **state})


async def everything(feed: Feed) -> list[dict]:
    return [json.loads(event.removeprefix("data: ")) async for event in feed.watch()]


async def test_the_first_word_leaves_at_once():
    feed = a_feed()
    watching = feed.watch()
    await anext(watching)
    began = time.perf_counter()
    feed.text(ID, 0, "Hi")
    assert json.loads((await anext(watching)).removeprefix("data: "))["text"] == "Hi"
    assert time.perf_counter() - began < feeds.FRAME_SECONDS / 2


async def test_a_fast_model_is_shown_once_per_screen_frame_and_loses_nothing():
    feed = a_feed()
    watching = asyncio.create_task(everything(feed))
    await asyncio.sleep(0)
    began = time.perf_counter()
    for number in range(500):
        feed.text(ID, 0, f"{number} ")
        if number % 10 == 0:
            await asyncio.sleep(0.001)
    seconds = time.perf_counter() - began
    feed.close()
    texts = [frame["text"] for frame in await watching if frame["type"] == "text"]
    assert "".join(texts) == "".join(f"{number} " for number in range(500))
    assert len(texts) <= seconds / feeds.FRAME_SECONDS + 3


async def test_a_part_never_overtakes_the_text_before_it():
    feed = a_feed()
    watching = asyncio.create_task(everything(feed))
    await asyncio.sleep(0)
    feed.text(ID, 0, "a")
    feed.text(ID, 0, "b")
    feed.send({"type": "part", "index": 1})
    feed.text(ID, 1, "c")
    feed.close()
    assert [frame.get("text", frame["type"]) for frame in await watching] == ["snapshot", "a", "b", "part", "c", "end"]


async def test_who_comes_late_gets_the_text_so_far_only_once():
    shown = []
    feed = Feed(lambda: {"type": "snapshot", "text": "".join(shown)})
    for piece in ("one ", "two ", "three "):
        shown.append(piece)
        feed.text(ID, 0, piece)
    late = asyncio.create_task(everything(feed))
    await asyncio.sleep(0)
    feed.text(ID, 0, "four")
    feed.close()
    first, *rest = await late
    assert first["text"] == "one two three "
    assert [frame.get("text") for frame in rest] == ["four", None]


async def test_who_comes_after_the_end_gets_the_result_and_the_end():
    feed = a_feed(text="all of it")
    feed.close()
    assert await everything(feed) == [{"type": "snapshot", "text": "all of it"}, {"type": "end"}]


async def test_a_silent_model_does_not_make_the_connection_look_dead(monkeypatch):
    monkeypatch.setattr(feeds, "QUIET_SECONDS", 0.01)
    feed = a_feed()
    watching = feed.watch()
    await anext(watching)
    assert (await anext(watching)).startswith(":")
    feed.text(ID, 0, "at last")
    assert "at last" in await anext(watching)


async def test_a_watcher_that_leaves_is_forgotten():
    feed = a_feed()
    watching = feed.watch()
    await anext(watching)
    assert len(feed._watchers) == 1
    await watching.aclose()
    assert feed._watchers == set()
