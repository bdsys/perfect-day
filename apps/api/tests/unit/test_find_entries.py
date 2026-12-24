"""Search words and the piece of text shown with a result (backlog P-5)."""

from __future__ import annotations

import pytest

from app.services.find_entries import MAX_WORDS, search_words, snippet


@pytest.mark.parametrize(
    ("typed", "words"),
    [
        ("zoo", ["zoo"]),
        ("  Zoo \n trip\t", ["Zoo", "trip"]),
        ("zoo Zoo ZOO", ["zoo"]),  # once is enough
        ("José café", ["Jose", "cafe"]),
        ("Jose\u0301", ["Jose"]),  # the accent as a character of its own
        ("Emma’s “zoo”", ["Emma's", '"zoo"']),
        ("100% a_b c\\d", ["100%", "a_b", "c\\d"]),
        ("a\x00b", ["a", "b"]),  # Postgres can't take a null character
        ("", []),
        (" \x00\n", []),
        ("\u0301", []),  # an accent on nothing
        ("動物園", ["動物園"]),
    ],
)
def test_search_words(typed, words):
    assert search_words(typed) == words


def test_a_long_text_is_looked_for_as_it_stands():
    exactly = " ".join(f"w{i}" for i in range(MAX_WORDS))
    assert len(search_words(exactly)) == MAX_WORDS
    assert search_words(f"{exactly}  and\nmore") == [f"{exactly} and more"]


LONG = (
    "Breakfast was slow. " * 20 + "Then José fed the giraffe at the zoo. " + "We went home. " * 30
)


def test_the_snippet_shows_the_first_match_with_whole_words_around_it():
    got = snippet(LONG, ["giraffe", "zoo"])
    assert "José fed the giraffe at the zoo." in got
    assert got.startswith("…") and got.endswith("…")
    assert len(got) <= 170
    assert LONG.split(got.strip("…"))[0].endswith(" ")  # never starts inside a word


@pytest.mark.parametrize("word", ["Jose", "JOSE", "GIRAFFE", "iraff"])
def test_the_snippet_finds_what_the_search_finds(word):
    assert "José fed the giraffe" in snippet(LONG, [word])


def test_a_match_only_in_the_title_shows_the_beginning():
    got = snippet(LONG, ["nowhere"])
    assert got.startswith("Breakfast was slow.") and got.endswith("…")


def test_short_empty_and_missing_text():
    assert snippet("At  the\n\nzoo.", ["zoo"]) == "At the zoo."
    assert snippet("", ["zoo"]) == snippet(None, ["zoo"]) == ""


def test_one_endless_word_is_still_cut():
    got = snippet("x" * 5000 + "zoo" + "y" * 5000, ["zoo"])
    assert "zoo" in got and len(got) <= 170
