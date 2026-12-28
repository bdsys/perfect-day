"""People with view-only access are sent the entry, never what it was made from, and the
diary without its settings.

Decision: Andrew, 2026-12-22. The calendar events behind an entry (titles, times,
descriptions, attendees, places) go to the owner and editors only. The entry page hid them
from viewers already; the API still sent them. An editor whose owner's plan doesn't allow
editors is a viewer here too. The diary's settings, the state of the owner's calendar and the
time a photo was taken stay with them as well (Andrew, 2026-12-24).

`test_no_get_endpoint_...` reads every GET endpoint in the API's own schema, so an endpoint
added later is read too, without touching this file.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.main import app
from app.models import (
    AutoCreationRule,
    BackfillRun,
    Enrichment,
    EntryRuleMatch,
    Invitation,
    LLMGeneration,
    ScanRun,
)
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_event,
    make_photo,
    make_user,
)
from tests.integration.talk_helpers import auth, comment, react, share

EVENT = {
    "summary": "Zorbing lesson",
    "location": "12811 Eighth Ave Suite B105",
    "description": "Gate code 4471",
    "start": {"dateTime": "2026-05-16T09:07:00-07:00"},
    "end": {"dateTime": "2026-05-16T09:43:00-07:00"},
    "attendees": [{"email": "coach.k@example.net", "displayName": "Coach Kettle"}],
    "status": "confirmed",
}
# What an editor gets with the entry (the address and attendees are the owner's alone, S-13).
EVENT_FOR_EDITORS = ("Zorbing lesson", "Gate code 4471", "T09:07", "T09:43")
EVENT_FOR_OWNER = (*EVENT_FOR_EDITORS, "12811 Eighth", "coach.k@", "Coach Kettle")
OTHER_SECRETS = {
    "the calendar's own event id": "gcal-ext-9931",
    "the photo's exact place": "47.1234",
    "the entry's exact place": "47.9876",
    "the diary's home": "47.5555",
    "the diary's home town": "Everett",
    "the diary's time zone": "Pacific/Chatham",
    "who the diary is about": "Norabelle",
    "how the AI should write": "like a sea shanty",
    "the time a photo was taken": "21:43:17",
    "the AI model": "model-x9",
    "an AI error": "ai-broke-badly",
    "a word the AI was unsure of": "Kettleflag",
    "a pending suggestion": "Suggested by the AI",
    "the rule that caught the event": "Zorb rule",
    "a draft": "Unfinished draft",
    "a deleted entry": "Thrown away",
    "a stored weather detail nobody chose to show": "raw-weather-extra",
    "the owner's email": "vp-owner@",
    "another member's email": "vp-aunt@",
    "an invited person's email": "vp-invited@",
}
# Empty is fine for these, a value is not, at any depth of any answer.
OWNER_AND_EDITOR_KEYS = {
    "events", "attendees", "rule_matches", "last_generation", "suggestion", "flagged_tokens",
    "body_source", "creation_source", "created_by", "ai_status", "lat", "lon", "model",
    "cost_usd", "events_calendar", "events_ingested", "entries_created", "plan",
    "taken_at", "slug", "subject_name", "subject_relation", "birth_date", "voice_override",
    "tone_hint", "location_name", "scan_enabled", "scan_interval_minutes", "last_scan_status",
    "next_scan_after", "consecutive_failures", "calendar", "people", "guest_photos",
}  # fmt: skip

PEOPLE = [("viewer", "family"), ("editor", "plus")]  # (stored role, the owner's plan)
PEOPLE_IDS = ["viewer", "editor whose owner's plan has no editors"]


async def _family(db, role: str, tier: str) -> SimpleNamespace:
    """A published entry made by the AI from one calendar event, with everything the API
    stores around it, a draft and a deleted entry; read by someone with *role*."""
    owner = await make_user(db, "vp-owner@example.com", display_name="Sam", subscription_tier=tier)
    reader = await make_user(db, "vp-reader@example.com", display_name="Mary")
    aunt = await make_user(db, "vp-aunt@example.com", display_name="Ana")
    diary = await make_diary(db, owner, name="Nora's Diary")
    diary.lat, diary.lon, diary.location_name = 47.555555, -122.555555, "Everett, Washington"
    diary.timezone, diary.subject_name = "Pacific/Chatham", "Norabelle"
    diary.subject_relation, diary.birth_date = "child", date(2023, 3, 14)
    diary.voice_override, diary.tone_hint = "third", "like a sea shanty"
    await share(db, diary, reader, role)
    await share(db, diary, aunt)
    entry = await make_entry(
        db, diary, date(2026, 5, 16), title="A big ball", body_markdown="We rolled.",
        status="published",
    )  # fmt: skip
    entry.published_at = datetime.now(UTC)
    entry.created_by, entry.creation_source, entry.body_source = "auto", "calendar_pick", "llm"
    entry.flagged_tokens = ["Kettleflag"]
    entry.suggested_title = "Suggested by the AI"
    entry.suggested_body_markdown = "Suggested by the AI"
    entry.suggested_at = datetime.now(UTC)
    entry.lat, entry.lon = 47.987654, -122.987654
    entry.location_name, entry.location_source = "Mukilteo, Washington", "event"
    await make_event(
        db, entry=entry, payload=EVENT, external_id="gcal-ext-9931",
        occurred_at=datetime(2026, 5, 16, 16, 7, tzinfo=UTC),
    )  # fmt: skip
    photo = await make_photo(
        db, user=owner, lat=47.123456, lon=-122.123456,
        taken_at=datetime(2026, 5, 16, 21, 43, 17, tzinfo=UTC),
    )  # fmt: skip
    await make_entry_photo(db, entry=entry, photo=photo)
    rule = AutoCreationRule(diary_id=diary.id, name="Zorb rule", condition={}, options={})
    db.add(rule)
    await db.flush()
    now = datetime.now(UTC)
    backfill = BackfillRun(
        diary_id=diary.id, from_date=date(2026, 1, 1), to_date=date(2026, 5, 1),
        sources=["google_calendar"], status="completed", events_ingested=41, entries_created=7,
    )  # fmt: skip
    db.add_all([
        EntryRuleMatch(entry_id=entry.id, rule_id=rule.id),
        LLMGeneration(
            entry_id=entry.id, model="model-x9", prompt_hash="h", status="failed",
            mode="events", error="ai-broke-badly",
        ),
        Enrichment(
            entry_id=entry.id, kind="weather", source="open_meteo", fetched_at=now,
            captured_for_at=datetime(2026, 5, 16, tzinfo=UTC),
            payload={
                "date": "2026-05-16", "weathercode": 3, "condition": "overcast",
                "temperature_min_c": 9.5, "temperature_max_c": 17.0, "extra": "raw-weather-extra",
            },
        ),
        ScanRun(
            diary_id=diary.id, triggered_by="beat", started_at=now, status="success",
            events_calendar=41, entries_created=7,
        ),
        backfill,
        Invitation(
            diary_id=diary.id, invited_email="vp-invited@example.com", role="viewer",
            token="hash", expires_at=now + timedelta(days=7),  # noqa: S106
        ),
    ])  # fmt: skip
    await make_entry(db, diary, title="Unfinished draft", body_markdown="Unfinished draft")
    trashed = await make_entry(db, diary, title="Thrown away", status="published")
    trashed.published_at = trashed.deleted_at = now
    # Something for the bell and the comments to say.
    await comment(db, entry, reader, "Fun!", at=now - timedelta(minutes=5))
    await comment(db, entry, aunt, "So round")
    await react(db, entry, aunt)
    await db.commit()
    return SimpleNamespace(
        owner=owner, reader=reader, diary=diary, entry=entry, photo=photo, rule=rule,
        backfill=backfill,
    )  # fmt: skip


def _filled(node, path: str = "") -> list[str]:
    """Where in a JSON answer an owner-and-editor field holds a value."""
    if isinstance(node, list):
        return [hit for i, item in enumerate(node) for hit in _filled(item, f"{path}[{i}]")]
    if not isinstance(node, dict):
        return []
    hits = [f"{path}.{k}" for k, v in node.items() if k in OWNER_AND_EDITOR_KEYS and v]
    return hits + [hit for k, v in node.items() for hit in _filled(v, f"{path}.{k}")]


def _leaks(response) -> list[str]:
    secrets = {f"event: {text}": text for text in EVENT_FOR_OWNER} | OTHER_SECRETS
    found = [what for what, text in secrets.items() if text in response.text]
    if "json" in response.headers.get("content-type", ""):
        found += _filled(response.json())
    return found


# Read by the picture tests (test_shared_photos.py), or not about a diary.
NOT_READ_HERE = {
    "/v1/photos/{photo_id}",  # the image itself: needs the photo store
    "/v1/photos/{photo_id}/copy",  # the same, to save
    "/v1/integrations/google/authorize",
    "/v1/integrations/google/callback",
}
# Values for query parameters an endpoint requires.
QUERY = {"q": "rolled", "month": "2026-05", "date": "2026-05-16"}


@pytest.mark.parametrize(("role", "tier"), PEOPLE, ids=PEOPLE_IDS)
async def test_no_get_endpoint_tells_a_viewer_what_an_entry_was_made_from(
    client, db_session, role, tier
):
    f = await _family(db_session, role, tier)
    ids = {
        "diary_id": f.diary.id, "entry_id": f.entry.id, "photo_id": f.photo.id,
        "rule_id": f.rule.id, "run_id": f.backfill.id, "user_id": f.owner.id,
    }  # fmt: skip
    leaks: dict[str, list[str]] = {}
    answered = set()
    for path, operations in app.openapi()["paths"].items():
        if "get" not in operations or path in NOT_READ_HERE:
            continue
        url, query = path, {}
        for p in operations["get"].get("parameters", []):
            if p["in"] == "path":
                url = url.replace(f"{{{p['name']}}}", str(ids.get(p["name"], uuid.uuid4())))
            elif p["in"] == "query" and p.get("required"):
                assert p["name"] in QUERY, f"{path}: add a value for ?{p['name']} to QUERY"
                query[p["name"]] = QUERY[p["name"]]
        r = await client.get(url, params=query, headers=auth(f.reader))
        assert r.status_code != 422, f"{path} wasn't read: {r.text}"
        if r.status_code == 200:
            answered.add(path)
        if found := _leaks(r):
            leaks[path] = found
    assert leaks == {}
    # The ones that matter did answer, so the check above looked at something.
    assert answered >= {
        "/v1/diaries", "/v1/diaries/{diary_id}", "/v1/diaries/{diary_id}/entries",
        "/v1/diaries/{diary_id}/entries/ai-status", "/v1/diaries/{diary_id}/entries/month",
        "/v1/entries/{entry_id}",
        "/v1/entries/{entry_id}/talk", "/v1/feed", "/v1/feed/summary", "/v1/bell",
    }  # fmt: skip


@pytest.mark.parametrize(("role", "tier"), PEOPLE, ids=PEOPLE_IDS)
async def test_a_viewer_still_gets_what_the_page_shows(client, db_session, role, tier):
    f = await _family(db_session, role, tier)

    one = (await client.get(f"/v1/entries/{f.entry.id}", headers=auth(f.reader))).json()
    [listed] = (
        await client.get(f"/v1/diaries/{f.diary.id}/entries", headers=auth(f.reader))
    ).json()

    for body in (one, listed):
        assert (body["title"], body["body_markdown"]) == ("A big ball", "We rolled.")
        assert body["status"] == "published"
        assert body["can_edit"] is False
        assert body["photos"] == [{"id": str(f.photo.id)}]
        # The town, but not that a calendar event gave it.
        assert body["location"] == {"name": "Mukilteo, Washington", "source": None, "far": False}
        [weather] = body["enrichments"]
        assert weather["kind"] == "weather"
        assert weather["payload"]["weathercode"] == 3
        assert weather["payload"]["temperature_max_c"] == 17.0
        for key in ("events", "rule_matches", "last_generation", "flagged_tokens", "plan"):
            assert key not in body
    assert one["temperature_unit"] == "F"
    assert listed["talk"] == {"reactions": 1, "comments": 2}


@pytest.mark.parametrize(("role", "tier"), PEOPLE, ids=PEOPLE_IDS)
async def test_finding_an_entry_tells_a_viewer_no_more_than_reading_it(
    client, db_session, role, tier
):
    """The month view, and the search, which is a POST the test above doesn't read."""
    f = await _family(db_session, role, tier)
    entries = f"/v1/diaries/{f.diary.id}/entries"
    found = {
        "id": str(f.entry.id), "title": "A big ball", "entry_date": "2026-05-16",
        "entry_end_date": None, "status": "published",
    }  # fmt: skip

    month = await client.get(f"{entries}/month", headers=auth(f.reader))
    assert month.json() == {
        "month": "2026-05", "first_month": "2026-05", "last_month": "2026-05",
        "months": ["2026-05"], "entries": [found],
    }  # fmt: skip

    async def search(words: str) -> dict:
        r = await client.post(f"{entries}/search", json={"q": words}, headers=auth(f.reader))
        assert r.status_code == 200, r.text
        return r.json()

    hit = {**found, "snippet": "We rolled."}
    assert await search("rolled") == {"entries": [hit], "more": False}
    # What the entry was made from, the AI's part, the places, a draft and a deleted entry:
    # the same answer as for words that are nowhere.
    for words in (
        "Zorbing", "Gate code", "Kettle", "Eighth Ave", "Zorb rule", "Suggested", "model-x9",
        "Mukilteo", "Everett", "Unfinished", "Thrown away", "nowhere at all",
    ):  # fmt: skip
        assert await search(words) == {"entries": [], "more": False}, words


@pytest.mark.parametrize(("role", "tier"), PEOPLE, ids=PEOPLE_IDS)
async def test_a_viewer_cannot_change_an_entry_or_learn_from_trying(
    client, db_session, role, tier
):
    f = await _family(db_session, role, tier)
    entry = f"/v1/entries/{f.entry.id}"
    for method, url in (
        ("PATCH", entry),
        ("DELETE", entry),
        ("POST", f"{entry}/publish"),
        ("POST", f"{entry}/unpublish"),
        ("POST", f"{entry}/suggestion/accept"),
        ("DELETE", f"{entry}/suggestion"),
        ("POST", f"{entry}/regenerate"),
        ("POST", f"{entry}/restore"),
        ("POST", f"/v1/diaries/{f.diary.id}/entries"),
    ):
        body = {"entry_date": "2026-05-17"} if method in ("PATCH", "POST") else None
        r = await client.request(method, url, json=body, headers=auth(f.reader))
        assert (method, url, r.status_code) == (method, url, 403)
        assert _leaks(r) == []


@pytest.mark.parametrize(("role", "tier"), PEOPLE, ids=PEOPLE_IDS)
async def test_a_viewer_gets_the_diary_without_its_settings(client, db_session, role, tier):
    f = await _family(db_session, role, tier)

    one = await client.get(f"/v1/diaries/{f.diary.id}", headers=auth(f.reader))
    [listed] = (await client.get("/v1/diaries", headers=auth(f.reader))).json()

    assert one.json() == listed == {
        "id": str(f.diary.id), "name": "Nora's Diary", "role": "viewer", "owner_name": "Sam",
        "owner": {"id": str(f.owner.id), "name": "Sam", "avatar": {"kind": "initial"}},
        "new_entries": 1, "new_photos": 0, "deletion_notice": None,
    }  # fmt: skip
    # The diary page asks this before it knows who is asking, so it answers, with only that.
    scan = await client.get(f"/v1/diaries/{f.diary.id}/scan", headers=auth(f.reader))
    assert (scan.status_code, scan.json()) == (200, {"can_scan": False})


async def test_an_editor_gets_no_settings_they_never_see(client, db_session):
    """Andrew, 2026-12-27. The time zone, the plan and guests' photos are what their work needs."""
    f = await _family(db_session, "editor", "family")
    [listed] = (await client.get("/v1/diaries", headers=auth(f.reader))).json()
    one = (await client.get(f"/v1/diaries/{f.diary.id}", headers=auth(f.reader))).json()
    assert listed == {
        "id": str(f.diary.id), "name": "Nora's Diary", "role": "editor", "owner_name": "Sam",
        "owner": {"id": str(f.owner.id), "name": "Sam", "avatar": {"kind": "initial"}},
        "new_entries": 1, "new_photos": 0, "deletion_notice": None,
        "timezone": "Pacific/Chatham", "plan": None, "guest_photos": listed["guest_photos"],
    }  # fmt: skip
    assert one["plan"]["plan_name"] == "Family"
    assert {**one, "plan": None} == listed
    scan = (await client.get(f"/v1/diaries/{f.diary.id}/scan", headers=auth(f.reader))).json()
    assert (scan["can_scan"], scan["calendar"]) == (False, "none")


async def test_scan_history_is_not_for_viewers(client, db_session):
    """It counts calendar events and drafts made. Owners and editors keep it."""
    f = await _family(db_session, "viewer", "family")
    editor = await make_user(db_session, "vp-editor@example.com")
    await share(db_session, f.diary, editor, "editor")
    scan = f"/v1/diaries/{f.diary.id}/scan"
    for url in (f"{scan}/runs", f"{scan}/backfill/{f.backfill.id}"):
        assert (await client.get(url, headers=auth(f.reader))).status_code == 403
        for keeper in (f.owner, editor):
            r = await client.get(url, headers=auth(keeper))
            assert r.status_code == 200
            assert '"entries_created":7' in r.text


async def test_the_owner_and_an_editor_keep_what_they_have(client, db_session):
    f = await _family(db_session, "editor", "family")
    for who, expected in ((f.owner, EVENT_FOR_OWNER), (f.reader, EVENT_FOR_EDITORS)):
        one = await client.get(f"/v1/entries/{f.entry.id}", headers=auth(who))
        listed = await client.get(
            f"/v1/diaries/{f.diary.id}/entries?status=published", headers=auth(who)
        )
        for r in (one, listed):
            for text in (*expected, "model-x9", "Kettleflag", "Zorb rule", "Suggested by the AI"):
                assert text in r.text
        body = one.json()
        assert body["can_edit"] is True
        assert (body["created_by"], body["creation_source"]) == ("auto", "calendar_pick")
        assert body["body_source"] == "llm"
        assert body["location"]["source"] == "event"
        assert body["plan"]["tier"] == "family"
        assert body["photos"][0]["taken_at"].startswith("2026-05-16T21:43:17")
    # Exact places stay the owner's alone.
    assert "47.1234" not in one.text
