"""Unit tests for the condition tree matcher (match_event)."""

from __future__ import annotations

import pytest

from app.workers.rules import match_event, tidy


def _payload(**kwargs) -> dict:
    return {
        "summary": kwargs.get("summary", ""),
        "description": kwargs.get("description", ""),
        "location": kwargs.get("location", ""),
        "attendees": kwargs.get("attendees", []),
    }


def test_title_contains_match():
    condition = {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Soccer practice")) is True


def test_title_contains_no_match():
    condition = {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Piano lesson")) is False


def test_case_sensitive_flag_is_ignored():
    condition = {"field": "title", "op": "contains", "value": "Soccer", "case_sensitive": True}
    assert match_event(condition, _payload(summary="soccer practice")) is True


def test_title_contains_case_sensitive_match():
    condition = {"field": "title", "op": "contains", "value": "Soccer", "case_sensitive": True}
    assert match_event(condition, _payload(summary="Soccer practice")) is True


def test_title_equals_match():
    condition = {"field": "title", "op": "equals", "value": "soccer", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Soccer")) is True


def test_title_equals_no_match():
    condition = {"field": "title", "op": "equals", "value": "soccer", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Soccer practice")) is False


def test_title_not_contains_match():
    condition = {"field": "title", "op": "not_contains", "value": "zoom", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Soccer practice")) is True


def test_title_not_contains_no_match():
    condition = {"field": "title", "op": "not_contains", "value": "soccer", "case_sensitive": False}
    assert match_event(condition, _payload(summary="Soccer practice")) is False


def test_empty_value_always_false():
    condition = {"field": "title", "op": "contains", "value": "", "case_sensitive": False}
    assert match_event(condition, _payload(summary="anything")) is False


def test_missing_field_no_match():
    condition = {"field": "location", "op": "contains", "value": "park", "case_sensitive": False}
    assert match_event(condition, {}) is False


def test_missing_field_not_contains_match():
    condition = {
        "field": "location",
        "op": "not_contains",
        "value": "zoom",
        "case_sensitive": False,
    }
    assert match_event(condition, {}) is True


def test_attendee_email_any_matches():
    condition = {
        "field": "attendee_email",
        "op": "contains",
        "value": "alice",
        "case_sensitive": False,
    }
    attendees = [{"email": "alice@example.com"}, {"email": "bob@example.com"}]
    assert match_event(condition, _payload(attendees=attendees)) is True


def test_attendee_email_none_matches():
    condition = {
        "field": "attendee_email",
        "op": "contains",
        "value": "charlie",
        "case_sensitive": False,
    }
    attendees = [{"email": "alice@example.com"}, {"email": "bob@example.com"}]
    assert match_event(condition, _payload(attendees=attendees)) is False


def test_attendee_email_empty_list_false():
    condition = {
        "field": "attendee_email",
        "op": "contains",
        "value": "alice",
        "case_sensitive": False,
    }
    assert match_event(condition, _payload(attendees=[])) is False


def test_and_both_true():
    condition = {
        "op": "AND",
        "children": [
            {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False},
            {"field": "location", "op": "contains", "value": "park", "case_sensitive": False},
        ],
    }
    assert match_event(condition, _payload(summary="Soccer practice", location="City Park")) is True


def test_and_one_false():
    condition = {
        "op": "AND",
        "children": [
            {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False},
            {"field": "location", "op": "contains", "value": "zoom", "case_sensitive": False},
        ],
    }
    assert (
        match_event(condition, _payload(summary="Soccer practice", location="City Park")) is False
    )


def test_or_one_true():
    condition = {
        "op": "OR",
        "children": [
            {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False},
            {"field": "title", "op": "contains", "value": "piano", "case_sensitive": False},
        ],
    }
    assert match_event(condition, _payload(summary="Piano lesson")) is True


def test_or_both_false():
    condition = {
        "op": "OR",
        "children": [
            {"field": "title", "op": "contains", "value": "soccer", "case_sensitive": False},
            {"field": "title", "op": "contains", "value": "piano", "case_sensitive": False},
        ],
    }
    assert match_event(condition, _payload(summary="Dentist appointment")) is False


def test_nested_and_of_or():
    condition = {
        "op": "AND",
        "children": [
            {
                "op": "OR",
                "children": [
                    {
                        "field": "title",
                        "op": "contains",
                        "value": "soccer",
                        "case_sensitive": False,
                    },
                    {
                        "field": "title",
                        "op": "contains",
                        "value": "swimming",
                        "case_sensitive": False,
                    },
                ],
            },
            {"field": "location", "op": "contains", "value": "park", "case_sensitive": False},
        ],
    }
    assert match_event(condition, _payload(summary="Soccer practice", location="City Park")) is True
    assert (
        match_event(condition, _payload(summary="Soccer practice", location="Indoor gym")) is False
    )
    assert match_event(condition, _payload(summary="Dentist", location="City Park")) is False


def test_empty_and_group_false():
    condition = {"op": "AND", "children": []}
    assert match_event(condition, _payload(summary="anything")) is False


def test_empty_or_group_false():
    condition = {"op": "OR", "children": []}
    assert match_event(condition, _payload(summary="anything")) is False


def test_attendee_email_not_contains_empty_list_true():
    """not_contains on empty attendees is vacuously True."""
    condition = {
        "field": "attendee_email",
        "op": "not_contains",
        "value": "zoom",
        "case_sensitive": False,
    }
    payload = _payload(attendees=[])
    assert match_event(condition, payload) is True


def test_attendee_email_not_contains_no_match():
    """not_contains when no attendee email contains the value."""
    condition = {
        "field": "attendee_email",
        "op": "not_contains",
        "value": "zoom",
        "case_sensitive": False,
    }
    payload = _payload(attendees=[{"email": "alice@example.com"}, {"email": "bob@example.com"}])
    assert match_event(condition, payload) is True


@pytest.mark.parametrize(
    "title,value,expected",
    [
        ("Emma soccer", "emma", True),
        ("Emma's party", "Emma", True),
        ("EMMA", "emma ", True),
        ("Planning", "Ann", False),
        ("Joanna", "Ann", False),
        ("Ann_B", "Ann", False),
        ("Zoë dentist", "zoë", True),
        ("Zoë dentist", "Zo", False),
        ("O'Neil visit", "O'Neil", True),
        ("Anne-Marie", "Anne-Marie", True),
        ("A.J. swim", "A.J", True),
        ("AXJ swim", "A.J", False),
        ("The  Lasses trip", "The Lasses", True),
        ("见 李明 today", "李明", True),
    ],
)
def test_contains_word(title, value, expected):
    leaf = {"field": "title", "op": "contains_word", "value": value}
    assert match_event(leaf, {"summary": title}) is expected


@pytest.mark.parametrize(
    "op,title,value,expected",
    [
        ("contains", "Emma soccer", "emma ", True),
        ("equals", " Soccer  practice ", "soccer practice", True),
        ("not_contains", "Emma soccer", "emma ", False),
        ("contains", "Emma", "   ", False),
        ("not_contains", "Emma", "   ", False),
    ],
)
def test_spaces_never_break_a_match(op, title, value, expected):
    leaf = {"field": "title", "op": op, "value": value}
    assert match_event(leaf, {"summary": title}) is expected


def test_unicode_forms_match():
    composed, decomposed = "Zo\u00eb", "Zoe\u0308"
    leaf = {"field": "title", "op": "contains_word", "value": composed}
    assert match_event(leaf, {"summary": f"{decomposed} dentist"}) is True
    assert tidy(decomposed) == composed


def test_tidy_trims_and_collapses_whitespace():
    assert tidy("  a \t b\n\nc  ") == "a b c"


def test_contains_word_any_attendee_email_matches():
    leaf = {"field": "attendee_email", "op": "contains_word", "value": "emma"}
    payload = {"attendees": [{"email": "dad@x.com"}, {"email": "emma@x.com"}]}
    assert match_event(leaf, payload) is True
    assert match_event(leaf, {"attendees": [{"email": "dad@x.com"}]}) is False


# Row 77: straight and curly apostrophes are the same character in every comparison.


@pytest.mark.parametrize(
    ("rule", "text"), [("O'Neil", "Party at O’Neil’s"), ("O’Neil", "party at o'neil's")]
)
def test_apostrophes_match_both_ways(rule, text):
    condition = {"field": "title", "op": "contains_word", "value": rule}
    assert match_event(condition, _payload(summary=text))


@pytest.mark.parametrize("ch", ["’", "‘", "‛", "ʼ", "＇", "`", "´"])
def test_every_apostrophe_equals_a_straight_one(ch):
    condition = {"field": "title", "op": "equals", "value": "Ann's party"}
    assert match_event(condition, _payload(summary=f"Ann{ch}s party"))


def test_contains_with_an_apostrophe():
    condition = {"field": "title", "op": "contains", "value": "Ann's"}
    assert match_event(condition, _payload(summary="Ann’s party"))


def test_same_as_ignores_apostrophe_style():
    from app.workers.rules import same_as

    leaf = {"field": "title", "op": "contains_word", "value": "o'neil"}
    assert same_as({"field": "title", "op": "contains_word", "value": "O’Neil"}, leaf)


# Row 77: a mark is part of the word; names in scripts without spaces match inside text.


def _word(value: str, text: str) -> bool:
    condition = {"field": "title", "op": "contains_word", "value": value}
    return match_event(condition, _payload(summary=text))


def test_a_mark_is_part_of_the_word():
    assert _word("मीरा", "मीरा का दिन")
    assert not _word("मीर", "मीरी का दिन")
    assert not _word("मीर", "मीरा का दिन")
    assert not _word("मीरा", "मीरां का दिन")


def test_names_inside_text_without_spaces():
    assert _word("李明", "今天李明去公园")
    assert _word("さくら", "きょうはさくらとこうえん")


def test_a_mixed_script_name_keeps_whole_words():
    assert _word("李明 Kim", "李明 Kim's day")
    assert not _word("李明 Kim", "李明 Kimberly")


def test_latin_whole_words_unchanged():
    assert not _word("Ann", "Planning")
    assert _word("Ann", "Ann's party")


def test_korean_still_needs_a_whole_word():
    assert not _word("지우", "지우개")


# Final review fixes (row 77): an emoji's variation selector or keycap is not part of a word;
# 々 is Han; Turkish dotted capital İ still matches i.


def test_an_emoji_next_to_a_word_does_not_join_it():
    assert _word("Soccer", "⚽️Soccer")
    assert _word("Emma", "❤️Emma's party")
    assert _word("Emma", "Emma❤️ party")
    assert _word("Emma", "1️⃣Emma")


def test_a_han_name_with_the_iteration_mark_matches_inside_text():
    assert _word("佐々木", "今日は佐々木さん")
    assert _word("奈々", "きょうは奈々とこうえん")


def test_turkish_capital_dotted_i_matches():
    assert _word("Ali", "ALİ'NİN günü")
