"""Names for chats."""

import pytest

from app.runs.titles import clean
from app.services.chats import title_from


@pytest.mark.parametrize(
    ("written", "title"),
    [
        ("Sourdough for beginners", "Sourdough for beginners"),
        ('"Sourdough for beginners."', "Sourdough for beginners"),
        ("Title: **Sourdough**\n\nThis title is short.", "Sourdough"),
        ("Why **bread** goes `stale`", "Why bread goes stale"),
        ("# Bread in C#", "Bread in C#"),
        ("What __init__ does with *args", "What __init__ does with *args"),
        ("\n\n「パンの作り方」", "「パンの作り方」"),
        ("The person asks about bread.\nA short name fits.\n</think>\n\nSourdough", "Sourdough"),
        ("Bread\x00 \ud83d\ude00", "Bread \U0001f600"),
        ("", None),
        ("  \n ", None),
        (
            "Sure, here is a title that sums up everything that was said in this chat so far, in some detail: Bread",
            None,
        ),
    ],
)
def test_only_the_name_itself_is_taken_from_what_a_model_writes(written, title):
    assert clean(written) == title


def test_the_first_words_are_cut_between_words():
    assert title_from("  How do I\nbake bread?  ") == "How do I bake bread?"
    long = title_from("How do I bake a loaf of bread that stays fresh for more than a week, please?")
    assert long == "How do I bake a loaf of bread that stays fresh for more…"
    assert title_from("   ") is None


def test_the_first_words_are_shown_without_the_signs_of_markdown():
    assert title_from("Why is **bread** `stale` after 2 ** 3 days?") == "Why is bread stale after 2 ** 3 days?"
