"""The numbers of scripts/measure.py are only worth something when the sums behind them are right."""

import pytest

from scripts.measure import Line, frames, has_text, percentile, table


def test_the_table_has_the_middle_the_slow_end_and_the_goal():
    line = Line("Until it answers", [float(ms) for ms in range(1, 101)], 15)
    assert table([line]).splitlines()[2:] == ["| Until it answers | 50.5 ms | 95.0 ms | 15 ms |"]
    assert table([Line("Memory", [108.84], 120, "MB")]).endswith("| Memory | 108.8 MB | 108.8 MB | 120 MB |")


@pytest.mark.parametrize(("percent", "value"), [(95, 19), (100, 20), (50, 10), (1, 1)])
def test_a_percentile_is_one_of_the_values(percent, value):
    assert percentile([*range(20, 0, -1)], percent) == value


def test_a_single_value_is_every_percentile():
    assert percentile([7.0], 5) == percentile([7.0], 95) == 7.0


def test_frames_are_read_and_the_signs_of_life_between_them_are_not():
    lines = ['data: {"type": "snapshot"}', "", ": still here", 'data: {"type": "end"}', ""]
    assert [frame["type"] for frame in frames(lines)] == ["snapshot", "end"]


def test_only_a_frame_with_words_of_the_reply_counts_as_text():
    text = {"type": "text", "id": "a", "index": 0, "text": "Hi"}
    begun = {"type": "part", "id": "a", "index": 0, "part": {"type": "text", "text": "Hi"}}
    assert has_text(text) and has_text(begun)
    assert not has_text(begun | {"part": {"type": "text", "text": ""}})
    assert not has_text(begun | {"part": {"type": "thinking", "text": "Hm"}})
    assert not has_text({"type": "end"})
