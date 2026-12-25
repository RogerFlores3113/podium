import pytest

from app import pace
from app.pace import Pace


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1000.0

    monkeypatch.setattr(pace.time, "monotonic", lambda: Clock.now)
    return Clock


def test_there_is_room_again_when_the_oldest_is_long_enough_ago(clock):
    door = Pace(most=2, seconds=60)
    assert door.allows()
    clock.now += 40
    assert door.allows()
    assert not door.allows()
    clock.now += 21
    assert door.allows(), "the first one is 61 seconds ago"
    assert not door.allows()


def test_what_was_refused_does_not_count(clock):
    door = Pace(most=1, seconds=60)
    assert door.allows()
    for _ in range(5):
        clock.now += 15
        door.allows()
    clock.now = 1000 + 61 + 61
    assert door.allows()


def test_every_key_has_room_of_its_own_and_is_forgotten(clock):
    door = Pace(most=1, seconds=60)
    assert door.allows("a") and door.allows("b")
    assert not door.allows("a")
    clock.now += 61
    assert door.allows("c")
    assert list(door._times) == ["c"]
