"""What the AI is sent, pinned (tracker rows 95 and 112).

The public "What we do with AI" page and the sign-up agreement tell families exactly
what reaches our AI partners. These tests fill every field a calendar event, a diary,
an entry and the day's weather can carry with a marker, build the real prompts, and
pin which markers come out. If one appears or disappears, the page and the agreement
are no longer true: change them together with the lists below.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.services import rule_suggestions
from app.workers.llm import build_prompt, title_for_ai

UPDATE_THE_PAGE = (
    "What the AI is sent changed: update the /ai page (apps/web/src/lib/aiPage.ts), "
    "the agreement text, and this list together."
)

# A Perfect Day private link inside an event's notes (an invitation's, row 107).
PRIVATE_LINK = "https://perfectday.andrewlass.com/p/MARKERPRIVATELINK"

EVENT_PAYLOAD = {
    "id": "MARKEREVENTID",
    "iCalUID": "MARKERICALUID",
    "recurringEventId": "MARKERRECURRING",
    "status": "confirmed",
    "visibility": "MARKERVISIBILITY",
    # Email addresses typed into an event's text (a school's contact, say) are removed too.
    "summary": "MARKERSUMMARY with markertitlemail@example.com",
    "location": "MARKERLOCATION (markerplacemail@example.com)",
    "description": f"MARKERDESCRIPTION {PRIVATE_LINK} Questions: Markernotes.Mail@School.org.",
    "start": {"dateTime": "2026-05-19T07:13:00+00:00", "timeZone": "MARKERTIMEZONE"},
    "end": {"dateTime": "2026-05-19T08:29:00+00:00"},
    "attendees": [
        {"displayName": "MARKERATTENDEENAME", "email": "markerattendee@example.com"},
        {"email": "markernameless@example.com"},
        {
            "displayName": "MARKERYESNAME",
            "email": "markeryes@example.com",
            "responseStatus": "accepted",
        },
        {
            "displayName": "MARKERMAYBENAME",
            "email": "markermaybe@example.com",
            "responseStatus": "tentative",
        },
        {
            "displayName": "MARKERNOREPLYNAME",
            "email": "markernoreply@example.com",
            "responseStatus": "needsAction",
        },
        {
            "displayName": "MARKERDECLINEDNAME",
            "email": "markerdeclined@example.com",
            "responseStatus": "declined",
        },
        {"email": "markerdeclinednameless@example.com", "responseStatus": "declined"},
    ],
    "creator": {"email": "markercreator@example.com", "displayName": "MARKERCREATORNAME"},
    "organizer": {"email": "markerorganizer@example.com", "displayName": "MARKERORGANIZERNAME"},
    "htmlLink": "https://calendar.google.com/MARKERHTMLLINK",
    "hangoutLink": "https://meet.google.com/MARKERHANGOUT",
    "conferenceData": {"entryPoints": [{"uri": "https://zoom.us/MARKERCONFERENCE"}]},
    "attachments": [{"fileUrl": "https://drive.google.com/MARKERATTACHMENT"}],
}

# The fields Open-Meteo's daily weather is stored with (app/workers/open_meteo.py).
WEATHER_PAYLOAD = {
    "date": "2026-05-19",
    "temperature_max_c": 21.5,
    "temperature_min_c": 11.0,
    "precipitation_mm": 0.0,
    "weathercode": 3,
    "condition": "MARKERWEATHER",
    "sunrise": "2026-05-19T05:01",
    "sunset": "2026-05-19T20:47",
}

DIARY = SimpleNamespace(
    name="MARKERDIARYNAME",
    subject_name="MARKERCHILDNAME",
    subject_relation="child",
    birth_date=date(2023, 3, 14),
    voice_override=None,
    tone_hint="MARKERTONE",
    home_place_name="MARKERHOMEPLACE",
    lat=47.123456,
    lon=-122.654321,
)
ENTRY = SimpleNamespace(
    entry_date=date(2026, 5, 19),
    entry_end_date=None,
    child_age="3 years, 2 months",  # what the API shows for this date
    title="MARKERENTRYTITLE",
    title_kept_from_ai=None,
    location_name="MARKERENTRYPLACE",
)
EVENT = SimpleNamespace(
    payload=EVENT_PAYLOAD,
    source="google_calendar",
    occurred_at=datetime(2026, 5, 19, 7, 13, tzinfo=UTC),
)
WEATHER = SimpleNamespace(kind="weather", payload=WEATHER_PAYLOAD)
PARENTS_TEXT = "MARKERPARENTSTEXT"

# Every marker above, by what it is. The value is what the page calls it.
MARKERS = {
    "MARKERSUMMARY": "event title",
    "MARKERLOCATION": "event place",
    "MARKERDESCRIPTION": "event notes",
    "07:13": "event time",
    "MARKERATTENDEENAME": "a guest stored without an answer",
    "MARKERYESNAME": "a guest who said yes",
    "MARKERMAYBENAME": "a guest who said maybe",
    "MARKERNOREPLYNAME": "a guest who never answered",
    "MARKERCHILDNAME": "the diary's name for the child",
    "child": "how the child is related to the diarist",
    "MARKERTONE": "the diary's tone",
    "MARKERWEATHER": "the day's weather",
    "MARKERENTRYTITLE": "the entry's title",
    "MARKERPARENTSTEXT": "the parent's own text",
    # Never sent:
    "MARKERDECLINEDNAME": "a guest who said no",
    "markerdeclined@example.com": "the email of a guest who said no",
    "markerdeclinednameless@example.com": "the email of a guest who said no",
    "markertitlemail@example.com": "an email in the event's title",
    "markerplacemail@example.com": "an email in the event's place",
    "Markernotes.Mail@School.org": "an email in the event's notes",
    "markerattendee@example.com": "an attendee's email",
    "markernameless@example.com": "an attendee's email",
    "markercreator@example.com": "the creator's email",
    "MARKERCREATORNAME": "the creator",
    "markerorganizer@example.com": "the organizer's email",
    "MARKERORGANIZERNAME": "the organizer",
    "MARKEREVENTID": "the event's id",
    "MARKERICALUID": "the event's id",
    "MARKERRECURRING": "the event's id",
    "MARKERTIMEZONE": "the calendar's time zone",
    "MARKERHTMLLINK": "the link to the event in Google Calendar",
    "MARKERHANGOUT": "the video call link",
    "MARKERCONFERENCE": "the video call link",
    "MARKERATTACHMENT": "the event's attachments",
    "MARKERPRIVATELINK": "Perfect Day's own private links",
    "MARKERDIARYNAME": "the diary's name",
    "MARKERHOMEPLACE": "the diary's home place",
    "47.123456": "the diary's home coordinates",
    "MARKERENTRYPLACE": "the entry's place",
    "2023": "the child's birth date, however it is written",
    "3 years": "the child's age",
}

# What each mode sends. Pinned: change only together with the page.
SENT_EVENTS = {
    "MARKERSUMMARY",
    "MARKERLOCATION",
    "MARKERDESCRIPTION",
    "07:13",
    "MARKERATTENDEENAME",
    "MARKERYESNAME",
    "MARKERMAYBENAME",
    "MARKERNOREPLYNAME",
    "MARKERCHILDNAME",
    "child",
    "MARKERTONE",
    "MARKERWEATHER",
}
SENT_HYBRID = SENT_EVENTS | {"MARKERENTRYTITLE", "MARKERPARENTSTEXT"}
SENT_POLISH = {"MARKERCHILDNAME", "child", "MARKERTONE", "MARKERENTRYTITLE", "MARKERPARENTSTEXT"}


def _found(text: str) -> set[str]:
    return {marker for marker in MARKERS if marker in text}


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("events", SENT_EVENTS), ("hybrid", SENT_HYBRID), ("polish", SENT_POLISH)],
)
def test_ai_input_is_pinned(mode: str, expected: set[str]) -> None:
    context, entry_data = build_prompt(
        DIARY, ENTRY, [EVENT], [WEATHER], mode=mode, body_seed=PARENTS_TEXT
    )
    found = _found(context + "\n" + entry_data)
    assert found == expected, UPDATE_THE_PAGE


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("events", SENT_EVENTS),
        ("hybrid", SENT_HYBRID - {"MARKERENTRYTITLE"}),
        ("polish", SENT_POLISH - {"MARKERENTRYTITLE"}),
    ],
)
def test_a_title_that_gives_the_birth_date_away_is_not_sent(mode: str, expected: set[str]) -> None:
    """Row 140. "5 months old" beside the entry's date is the child's birth date, and
    "Emma's birthday" its day and month, whichever way a prompt is built."""
    entry = SimpleNamespace(**{**vars(ENTRY), "title_kept_from_ai": "MARKERENTRYTITLE"})
    context, entry_data = build_prompt(
        DIARY, entry, [EVENT], [WEATHER], mode=mode, body_seed=PARENTS_TEXT
    )
    assert _found(context + "\n" + entry_data) == expected, UPDATE_THE_PAGE
    assert "CURRENT_TITLE" not in entry_data


@pytest.mark.parametrize(
    ("title", "sent"),
    [
        ("Emma’s birthday", ""),
        ("Emma’s birthday ", ""),  # a stray space isn't a new title
        ("Emma’s birthday at the lake", "Emma’s birthday at the lake"),  # their own words
        ("Birthday", "Birthday"),
        (None, ""),
    ],
)
def test_the_apps_title_is_kept_back_only_while_it_is_the_apps(title, sent) -> None:
    entry = SimpleNamespace(title=title, title_kept_from_ai="Emma’s birthday")
    assert title_for_ai(entry) == sent
    # The same words typed by hand, on an entry the app didn't title, are the parent's own.
    by_hand = SimpleNamespace(title="Emma’s birthday", title_kept_from_ai=None)
    assert title_for_ai(by_hand) == "Emma’s birthday"


def test_every_prompt_with_an_entry_in_it_is_built_in_one_place() -> None:
    """build_prompt is where a title is held back. Whatever else calls an AI provider has to
    be added here on purpose: drafts of every kind (scan, Regenerate, polish, catch-up), on
    the local gateway or not, and the compare tool all go through it; rule suggestions read
    calendar events only and gateway checks send fixed words."""
    import re
    from pathlib import Path

    import app

    root = Path(app.__file__).parent
    texts = {str(p.relative_to(root)): p.read_text() for p in root.rglob("*.py")}
    calls = {n for n, t in texts.items() if re.search(r"\.generate\(", t)}
    assert calls == {
        "services/ai_meter.py",  # passes on what its caller built
        "services/llm_compare.py",
        "services/rule_suggestions.py",
        "workers/llm.py",
    }, UPDATE_THE_PAGE
    for name in ("services/llm_compare.py", "workers/llm.py"):
        assert "build_prompt(" in texts[name], name
    assert "Entry.title" not in texts["services/rule_suggestions.py"]
    assert "entry.title" not in texts["services/rule_suggestions.py"]
    # The title goes into a prompt through title_for_ai, and nowhere else.
    prompts = texts["workers/llm.py"].split("def build_prompt(")[1].split("\ndef ")[0]
    assert "entry.title" not in prompts and "title_for_ai(entry)" in prompts


@pytest.mark.parametrize("mode", ["events", "hybrid"])
def test_guests_are_sent_as_invited_and_a_no_is_not_counted(mode: str) -> None:
    _, entry_data = build_prompt(
        DIARY, ENTRY, [EVENT], [WEATHER], mode=mode, body_seed=PARENTS_TEXT
    )
    # Two guests have no name; one of them said no, so one is counted.
    assert (
        'invited: "MARKERATTENDEENAME, MARKERYESNAME, MARKERMAYBENAME, MARKERNOREPLYNAME '
        'and 1 other"'
    ) in entry_data, UPDATE_THE_PAGE
    assert "attendee" not in entry_data.lower().replace("markerattendeename", "")


def test_no_email_or_private_link_is_ever_sent() -> None:
    for mode in ("events", "hybrid", "polish"):
        context, entry_data = build_prompt(
            DIARY, ENTRY, [EVENT], [WEATHER], mode=mode, body_seed=PARENTS_TEXT
        )
        text = context + "\n" + entry_data
        assert "@" not in text, UPDATE_THE_PAGE
        assert "perfectday.andrewlass.com" not in text, UPDATE_THE_PAGE


class _Rows:
    """What the suggestions' query streams: the event's columns that _sent reads."""

    def __init__(self, payloads):
        self._payloads = payloads

    async def __aiter__(self):
        for n, payload in enumerate(self._payloads):
            yield SimpleNamespace(
                id=n, source="google_calendar", occurred_at=None, payload=payload
            )

    async def close(self) -> None:
        return None


class _Db:
    def __init__(self, payloads):
        self._payloads = payloads

    async def stream(self, _statement):
        return _Rows(self._payloads)

    async def execute(self, _statement):
        return []  # none is private


SENT_RULE_SUGGESTIONS = {"MARKERSUMMARY", "MARKERLOCATION"}


async def test_rule_suggestion_input_is_pinned() -> None:
    import uuid

    sent = await rule_suggestions._sent(_Db([EVENT_PAYLOAD]), uuid.uuid4(), [])
    system, heading, events = rule_suggestions.build_prompt(sent)
    found = _found(heading + "\n" + events)
    assert found == SENT_RULE_SUGGESTIONS, UPDATE_THE_PAGE
    assert "@" not in events, UPDATE_THE_PAGE


def test_no_code_that_reaches_the_ai_knows_the_birth_date() -> None:
    """The settings screen says the AI never gets it."""
    from pathlib import Path

    import app

    root = Path(app.__file__).parent
    files = set((root / "workers").rglob("*.py")) | {root / "services" / "rule_suggestions.py"}
    files |= {p for p in (root / "services").glob("*.py") if "app.workers.llm" in p.read_text()}
    assert root / "workers" / "llm.py" in files
    touching = {
        p.name for p in files if "birth_date" in p.read_text() or "child_age" in p.read_text()
    }
    assert touching == set(), UPDATE_THE_PAGE
