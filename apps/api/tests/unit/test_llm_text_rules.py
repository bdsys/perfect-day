"""Unit tests: draft text rules (TR-7 verify words, TR-8 attendee emails, TR-9 plain text)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from app.workers.llm import (
    SYSTEM_PROMPT_EVENTS,
    SYSTEM_PROMPT_HYBRID,
    SYSTEM_PROMPT_POLISH,
    _build_fallback_body,
    _format_event_line,
    _strip_markdown,
    validate_citation,
)


def _event(payload: dict) -> MagicMock:
    m = MagicMock()
    m.payload = payload
    m.source = "google_calendar"
    m.occurred_at = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
    return m


def _flagged(
    body: str, source: dict | None = None, known_words: str = "", title: str = ""
) -> list[str]:
    events = [_event(source or {"summary": "Park"})]
    out = {"title": title, "title_facts_used": [], "body_markdown": body, "facts_used": [1]}
    ok, _, flagged = validate_citation(out, events, known_words=known_words)
    assert ok
    return flagged


def test_subject_name_not_flagged():
    assert _flagged("Mia played soccer.", {"summary": "soccer"}, known_words="Mia") == []


def test_sentence_starter_not_flagged():
    assert _flagged("After lunch they swam.", {"summary": "lunch swim"}) == []


def test_invented_name_at_sentence_start_flagged():
    assert _flagged("Grandma visited.", {"summary": "visit"}) == ["Grandma"]


# Row 169: a capital in a title or at a sentence start says nothing about an ordinary word.


def test_ordinary_words_in_a_title_not_flagged():
    assert _flagged("", title="Splashing Morning Adventure") == []


@pytest.mark.parametrize(
    "body",
    [
        "Lunch came next.",
        "They swam. Lunch came next.",
        "They swam.\nLunch came next.",
        "“Lunch came next.”",
        'They swam. "Lunch came next."',
        "- Lunch came next.\n- Swimming came first.",
        "Didn't stop.",
        "Didn’t stop.",
    ],
)
def test_an_ordinary_word_at_a_sentence_start_not_flagged(body: str):
    assert _flagged(body) == []


@pytest.mark.parametrize(
    ("title", "word"),
    [
        ("Lunch With Priya", "Priya"),
        ("Morning With River", "River"),
        ("Lunch With Grandma", "Grandma"),
        ("Two Slides", "Two"),
    ],
)
def test_names_people_and_numbers_in_a_title_flagged(title: str, word: str):
    assert _flagged("", title=title) == [word]


def test_a_capital_inside_a_sentence_flagged():
    assert _flagged("They saw the Museum.") == ["Museum"]


def test_the_same_word_at_a_start_and_inside_a_sentence_flagged_once():
    assert _flagged("Museum day. They saw the Museum.") == ["Museum"]


@pytest.mark.parametrize("lead", ["Mr.", "Mrs.", "Ms.", "Dr.", "St.", "J."])
def test_a_surname_that_is_a_word_flagged(lead: str):
    assert "Draper" in _flagged(f"They met {lead} Draper there.")
    assert "Draper" in _flagged("", title=f"Lunch With {lead} Draper")


def test_a_common_opener_after_a_letter_and_a_full_stop_not_flagged():
    assert _flagged("They took trail B. Then they swam.") == []


def test_thousands_of_empty_lines_are_quick():
    started = time.perf_counter()
    assert _flagged("\n" * 20_000 + "they saw the Museum.") == ["Museum"]
    assert time.perf_counter() - started < 1  # milliseconds; it took 8 seconds once


@pytest.mark.parametrize("body", ["They saw the “Museum” there.", "They went - Museum and all."])
def test_a_quote_or_dash_inside_a_sentence_is_not_a_start(body: str):
    assert _flagged(body) == ["Museum"]


def test_case_insensitive_match():
    assert _flagged("Soccer Park", {"summary": "soccer park"}) == []


def test_known_words_apply_in_polish_mode():
    out = {"title": "", "body_markdown": "Mia swam."}
    _, _, flagged = validate_citation(out, [], mode="polish", body_seed="swam", known_words="Mia")
    assert flagged == []


def test_known_words_apply_on_invalid_index_path():
    out = {"title": "", "body_markdown": "x", "facts_used": [9]}
    ok, _, flagged = validate_citation(out, [_event({})], known_words="Mia")
    assert ok is False and flagged == []


def test_nameless_attendees_never_send_email():
    ev = _event({"summary": "Play", "attendees": [
        {"displayName": "Ana"}, {"email": "x@y.com"}, {"email": "z@y.com"}]})
    line = _format_event_line(1, ev)
    assert 'invited: "Ana and 2 others"' in line
    assert "@" not in line


def test_one_nameless_attendee_alongside_name():
    ev = _event({"summary": "Play", "attendees": [
        {"displayName": "Ana"}, {"email": "x@y.com"}]})
    assert 'invited: "Ana and 1 other"' in _format_event_line(1, ev)


def test_all_nameless_attendees():
    ev = _event({"summary": "Play", "attendees": [{"email": "x@y.com"}]})
    line = _format_event_line(1, ev)
    assert 'invited: "1 person"' in line
    assert "@" not in line


def test_all_nameless_attendees_plural():
    ev = _event({"summary": "Play", "attendees": [{"email": "x@y.com"}, {"email": "z@y.com"}]})
    assert 'invited: "2 people"' in _format_event_line(1, ev)


# --- Guests: someone who said no is left out; everyone else was invited, not there ---


def _guest(name: str = "", answer: str | None = None) -> dict:
    guest = {"displayName": name, "email": f"{name or 'x'}@example.com".lower()}
    return guest if answer is None else {**guest, "responseStatus": answer}


def test_a_guest_who_said_no_is_left_out_by_name():
    ev = _event({"summary": "Play", "attendees": [
        _guest("Ana", "accepted"), _guest("Bob", "declined")]})
    line = _format_event_line(1, ev)
    assert 'invited: "Ana"' in line
    assert "Bob" not in line


def test_guests_who_said_no_are_left_out_of_the_count():
    ev = _event({"summary": "Play", "attendees": [
        _guest("Ana"), _guest(answer="needsAction"), _guest(answer="declined")]})
    assert 'invited: "Ana and 1 other"' in _format_event_line(1, ev)


def test_an_event_everyone_said_no_to_names_nobody():
    ev = _event({"summary": "Play", "attendees": [
        _guest("Bob", "declined"), _guest(answer="declined")]})
    assert _format_event_line(1, ev).endswith('"Play"</event>')


@pytest.mark.parametrize("answer", ["accepted", "tentative", "needsAction", "", None])
def test_any_other_answer_or_none_stays_as_invited(answer):
    ev = _event({"summary": "Play", "attendees": [_guest("Ana", answer)]})
    assert 'invited: "Ana"' in _format_event_line(1, ev)


def test_a_guest_whose_name_is_an_email_address_is_only_counted():
    ev = _event({"summary": "Play", "attendees": [
        {"displayName": "bob@example.com", "email": "bob@example.com"}, _guest("Ana")]})
    line = _format_event_line(1, ev)
    assert 'invited: "Ana and 1 other"' in line
    assert "@" not in line


def test_word_check_flags_a_guest_who_said_no():
    src = {"summary": "Play", "attendees": [_guest("Ana"), _guest("Bob", "declined")]}
    assert _flagged("Ana and Bob were invited.", src) == ["Bob"]


def test_fallback_body_names_no_guests():
    ev = _event({"summary": "Play", "attendees": [_guest("Ana"), _guest("Bob", "declined")]})
    title, body = _build_fallback_body([ev], datetime(2026, 5, 1).date())
    assert "Ana" not in title + body and "Bob" not in title + body


def test_prompts_with_events_say_invited_is_not_attendance():
    for p in (SYSTEM_PROMPT_EVENTS, SYSTEM_PROMPT_HYBRID):
        assert "asked to come, not people known to have come" in p


def test_fallback_body_has_no_markdown():
    ev = _event({
        "summary": "Standup", "location": "Zoom",
        "start": {"dateTime": "2026-05-01T09:00:00+00:00"},
        "end": {"dateTime": "2026-05-01T09:30:00+00:00"},
    })
    _, body = _build_fallback_body([ev], datetime(2026, 5, 1).date())
    assert "**" not in body
    assert body.strip() == "- 09:00–09:30  Standup — Zoom"


def test_prompt_forbids_markdown():
    for p in (SYSTEM_PROMPT_EVENTS, SYSTEM_PROMPT_HYBRID, SYSTEM_PROMPT_POLISH):
        assert "Write plain sentences. Do not use Markdown (no **, #, or _ formatting)." in p


def test_short_invented_name_not_hidden_by_substring():
    assert _flagged("We met Tom at the park.", {"summary": "tomorrow"}) == ["Tom"]


# --- TR-9: Markdown markers are stripped from model text before it is stored ---


def test_strip_markdown_removes_paired_emphasis():
    assert _strip_markdown("**Mia** swam at __Lake Pleasant__.") == "Mia swam at Lake Pleasant."


def test_strip_markdown_removes_leading_heading_marker():
    assert _strip_markdown("# Day at the beach\nWe swam.") == "Day at the beach\nWe swam."
    assert _strip_markdown("We swam.\n###### Later\nWe ate.") == "We swam.\nLater\nWe ate."


def test_strip_markdown_leaves_single_markers_and_bullets():
    assert _strip_markdown("snake_case and 2*3") == "snake_case and 2*3"
    assert _strip_markdown("- swim\n- lunch") == "- swim\n- lunch"
    assert _strip_markdown("Mia was #1 today.") == "Mia was #1 today."


# --- Verify words: the haystack is the event text the model was shown ---


def test_name_after_newline_in_description_is_supported():
    src = {"summary": "Soccer", "description": "Carpool:\nSarah drives"}
    assert _flagged("Sarah drove everyone to soccer.", src) == []


def test_attendee_email_does_not_support_a_name():
    src = {"summary": "Visit", "attendees": [{"email": "grandma.tom@x.com"}]}
    assert _flagged("Grandma came.", src) == ["Grandma"]


def test_json_key_does_not_support_a_word():
    # "location" is a key in the payload but not in the event line the model saw.
    src = {"summary": "Park", "location": ""}
    assert _flagged("They liked the Location.", src) == ["Location"]
    assert _flagged("They liked the Summary.", {"summary": "Park"}) == ["Summary"]


def test_invented_count_at_sentence_start_flagged():
    assert _flagged("Three friends came.", {"summary": "Park"}) == ["Three"]
