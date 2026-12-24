"""Cutting text into passages that are easy to find and honest to quote."""

import time

import pytest

from app.services.chunks import OVERLAP, SIZE, Piece, cut, pieces, split

SENTENCE = "This sentence has exactly sixty characters, spaces included. "


def test_text_without_words_gives_no_passages():
    assert split("") == []
    assert split(" \n\n \t ") == []


def test_a_short_text_is_one_passage():
    assert split("  Hello there. How are you?\n") == ["Hello there. How are you?"]


def test_no_passage_is_longer_than_allowed():
    text = (SENTENCE * 7 + "\n\n") * 5 + "word " * 400 + "x" * 1_300
    assert max(len(passage) for passage in split(text)) <= SIZE


def test_a_passage_ends_where_a_sentence_ends():
    passages = split(SENTENCE * 30)
    assert len(passages) > 3
    assert all(passage.startswith("This") and passage.endswith(".") for passage in passages)


def test_a_passage_repeats_the_last_sentence_of_the_one_before():
    numbered = " ".join(f"Number {number} is a sentence of its own." for number in range(60))
    first, second, *_ = split(numbered)
    last_sentence = first[first.rindex("Number") :]
    assert second.startswith(last_sentence)
    assert len(last_sentence) <= OVERLAP


def test_a_long_last_sentence_is_not_repeated_when_the_next_one_would_not_fit():
    long, other = "a" * 400 + ".", "b" * 300 + "."
    assert split(f"{long} {other}") == [long, other]


def test_a_sentence_longer_than_a_passage_is_cut_between_words():
    words = [f"word{number}" for number in range(300)]
    passages = split(" ".join(words))
    assert " ".join(passages).split() == words


def test_a_table_is_cut_between_its_rows():
    rows = [f"{number},Alice Example,12.50,paid" for number in range(200)]
    passages = split("\n".join(rows))
    assert "\n".join(passages).split("\n") == rows


def test_a_word_longer_than_a_passage_is_cut_anywhere():
    passages = split("x" * 1_200)
    assert "".join(passages) == "x" * 1_200
    assert max(map(len, passages)) == SIZE


def test_chinese_text_is_cut_after_its_own_full_stop():
    passages = split("这是一个完整的句子。" * 100)
    assert len(passages) > 1
    assert all(passage.endswith("。") for passage in passages)


def test_every_passage_is_an_exact_quote_from_the_text():
    text = "# Title\n\nOne  sentence.   Another one!\n\n\n- a list\n- of things\n\n" + SENTENCE * 20
    assert all(passage in text for passage in split(text))


def test_blank_lines_between_paragraphs_stay_in_a_passage():
    assert split("First paragraph\n\nSecond paragraph") == ["First paragraph\n\nSecond paragraph"]


def test_a_paragraph_ends_a_sentence_that_has_no_full_stop():
    heading, body = "A heading without a full stop", SENTENCE * 8
    passages = split(f"{heading}\n\n{body}\n\n{heading}\n\n{body}")
    assert not any(heading in passage[40:] and passage.endswith("without") for passage in passages)
    assert all(passage.endswith((".", "stop")) for passage in passages)


def test_pieces_carry_the_page_they_come_from():
    assert pieces("", ["On page one.", "", "On page three."]) == [Piece("On page one.", 1), Piece("On page three.", 3)]


def test_pieces_of_a_file_without_pages_have_no_page():
    assert pieces("Only text.", None) == [Piece("Only text.", None)]


def test_a_passage_never_runs_over_two_pages():
    pages = ["This sentence starts on one page and", "ends on the next."]
    assert [piece.page for piece in pieces("", pages)] == [1, 2]


def test_the_parts_of_a_text_make_up_the_whole_text():
    text = "line one\n" * 300 + "x" * 5_000 + "\n\n  end  "
    parts = cut(text, 1_000)
    assert "".join(parts) == text
    assert max(map(len, parts)) <= 1_000


def test_a_part_ends_with_a_whole_line_where_there_is_one():
    parts = cut("a line of text\n" * 200, 1_000)
    assert all(part.endswith("text\n") for part in parts)


def test_an_empty_text_has_no_parts():
    assert cut("", 1_000) == []


@pytest.mark.parametrize("text", ["\n" * 300_000, " " * 300_000, "a\n" * 150_000, ". " * 150_000, "\n \t" * 100_000])
def test_strange_text_does_not_take_long(text):
    started = time.perf_counter()
    split(text)
    assert time.perf_counter() - started < 3
