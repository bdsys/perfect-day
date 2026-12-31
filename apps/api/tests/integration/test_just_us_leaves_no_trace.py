"""Just for us: someone who can't edit the diary can't tell that such an entry exists.

The person asks the API everything it can be asked, before and after a private entry (with a
photo, comments and a reaction) is in the diary: every answer must be the same. The endpoints
come from the app itself, so a new one is asked too; if its path has a new kind of id, the
test fails until that is added to PATH_IDS.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute

from app.models import Entry, EntryComment, EntryReaction
from app.services.email.roundup import lines_for
from app.services.on_this_day import year_before
from tests.fixtures.factories import make_entry_photo
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import ago, auth, comment, make_family, share

HIDDEN = uuid.uuid4()
OTHER = uuid.uuid4()  # for ids that have nothing to do with entries

# What to put in each path. An endpoint with `entry_id` is asked about the hidden entry.
PATH_IDS = {
    "entry_id": HIDDEN,
    "diary_id": None,  # the family's diary
    "photo_id": None,  # the hidden entry's photo
    "user_id": None,  # who commented on the hidden entry
    "comment_id": OTHER,
    "share_id": OTHER,
    "avatar_id": OTHER,
    "import_id": OTHER,
    "invitation_id": OTHER,
    "party_id": OTHER,
    "rule_id": OTHER,
    "run_id": OTHER,
    "token": "no-such-link",
    "wish_list_id": OTHER,
}

# Endpoints asked in more ways than one.
QUERIES: dict[str, list[dict[str, str]]] = {
    "/v1/diaries/{diary_id}/entries": [
        {"status": "published"},
        {"status": "just_us"},
        {"status": "draft"},
        {"from": "2026-01-01", "to": "2099-01-01"},
        {"cursor": str(HIDDEN)},
    ],
    "/v1/diaries/{diary_id}/entries/month": [{"month": "2026-12"}],
    "/v1/photos/{photo_id}": [{"kind": k} for k in ("thumb", "original", "screen")],
}

# POST endpoints that only answer a question, such as a search, and what to ask them.
POSTS_THAT_READ: dict[str, dict[str, Any]] = {
    "/v1/diaries/{diary_id}/entries/search": {"q": "hard"},
}

# Different on every call, or reaching Google; none of them reads a diary.
SKIP = {"/v1/integrations/google/authorize", "/v1/integrations/google/callback"}

# A body each endpoint accepts: with a wrong one it would answer 422 whatever the entry is.
BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", "/v1/entries/{entry_id}/talk/seen"): {"up_to": "2026-12-29T10:00:00Z"},
    ("POST", "/v1/diaries/{diary_id}/talk/seen"): {"up_to": "2026-12-29T10:00:00Z"},
    ("PATCH", "/v1/entries/{entry_id}"): {"title": "Mine now"},
    ("PUT", "/v1/entries/{entry_id}/audience"): {"audience": "everyone"},
    ("PUT", "/v1/entries/{entry_id}/reaction"): {"kind": "love"},
    ("POST", "/v1/entries/{entry_id}/comments"): {"body": "Hello?"},
    ("PUT", "/v1/entries/{entry_id}/comments/{comment_id}/reaction"): {"kind": "love"},
    ("POST", "/v1/entries/{entry_id}/photos"): {"photo_id": str(OTHER)},
    ("POST", "/v1/entries/{entry_id}/photo-shares"): {"photo_ids": [str(OTHER)]},
    ("POST", "/v1/entries/{entry_id}/always-rule"): {"title": "Swim lesson"},
    ("POST", "/v1/entries/{entry_id}/tags"): {"user_id": str(OTHER)},
    ("POST", "/v1/entries/{entry_id}/tags/remove"): {"user_id": str(OTHER)},
}


def _api_routes(routes) -> Iterator[APIRoute]:
    # FastAPI wraps an included router, so app.routes alone lists only the top level.
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _api_routes(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def _routes(client) -> list[tuple[str, str]]:
    """Every endpoint with its full path, which only the schema has."""
    app = client._transport.app
    hidden = [r.path for r in _api_routes(app.routes) if not r.include_in_schema]
    assert hidden == [], "not in the schema, so this test wouldn't ask them"
    found = sorted(
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        if path.startswith("/v1/")
        for method in methods
    )
    assert len(found) > 100, "the test no longer finds the app's endpoints"
    return found


@pytest.fixture
async def f(client, db_session) -> SimpleNamespace:
    """Nora's Diary with one published entry. Mary and Ana view it, Uma edits
    it, Eve isn't in it."""
    f = await make_family(db_session)
    f.diary_id = f.diary.id
    editor = await share_as_editor(db_session, f)
    f.editor = editor
    await comment(db_session, f.entry, f.mary, "Lovely")
    f.photo_id = await upload_photo(client, auth(f.owner), jpeg_with_exif())
    # Uma has a picture, so asking for it would show that she commented somewhere.
    r = await client.put(
        "/v1/auth/me/avatar",
        content=jpeg_with_exif(),
        headers={**auth(editor), "Content-Type": "image/jpeg"},
    )
    assert r.status_code == 200, r.text
    return f


async def share_as_editor(db, f):
    from tests.fixtures.factories import make_user

    editor = await make_user(db, display_name="Uma")
    await share(db, f.diary, editor, role="editor")
    return editor


async def _add_entry(db, f, status: str, *, a_year_old: bool = False) -> None:
    """It was once for everyone: Mary commented before Uma did, and Ana reacted.

    *a_year_old*: about this day last year, so "On this day" would bring it back; published
    before the last 7 days and with a photo added today, so the photo is what would be new.
    """
    today = datetime.now(ZoneInfo(f.diary.timezone)).date()
    entry = Entry(
        id=HIDDEN,
        diary_id=f.diary_id,
        entry_date=year_before(today) if a_year_old else date(2026, 12, 1),
        title="Only for the two of us",
        body_markdown="A hard day.",
        status=status,
        created_by="manual",
        published_at=ago(days=10) if a_year_old else datetime.now(UTC),
        published_by_user_id=f.owner.id,
    )
    db.add(entry)
    await db.flush()
    photo = SimpleNamespace(id=uuid.UUID(f.photo_id))
    await make_entry_photo(db, entry=entry, photo=photo)  # type: ignore[arg-type]
    for who, when in ((f.mary, 3), (f.editor, 1)):
        db.add(
            EntryComment(entry_id=HIDDEN, user_id=who.id, body="Oh no", created_at=ago(hours=when))
        )
    db.add(EntryReaction(entry_id=HIDDEN, user_id=f.ana.id, kind="cry"))
    await db.commit()


def _same_every_time(body: Any) -> Any:
    """Without what differs between two calls anyway."""
    if isinstance(body, dict):
        return {k: _same_every_time(v) for k, v in body.items() if k != "as_of"}
    return [_same_every_time(v) for v in body] if isinstance(body, list) else body


async def _everything(client, db, f, who) -> dict[str, Any]:
    """What *who* (None: signed out) is told by every endpoint that only reads, and by the
    Sunday email."""
    ids = {**PATH_IDS, "diary_id": f.diary_id, "photo_id": f.photo_id, "user_id": f.editor.id}
    told: dict[str, Any] = {}
    for method, path in _routes(client):
        body = POSTS_THAT_READ.get(path) if method == "POST" else None
        if (method != "GET" and body is None) or path in SKIP:
            continue
        new = set(re.findall(r"{(\w+)}", path)) - ids.keys()
        assert not new, f"{path}: say in PATH_IDS what to put in {new}"
        url = path.format(**ids)
        for query in [{}, *QUERIES.get(path, [])]:
            r = await client.request(
                method, url, params=query, json=body, headers=auth(who) if who else {}
            )
            is_json = r.headers.get("content-type", "").startswith("application/json")
            said = _same_every_time(r.json()) if is_json else hashlib.sha256(r.content).hexdigest()
            told[f"{path} {query}"] = (r.status_code, said)
    if who:
        # A little later, so that all of it is in the week.
        lines = await lines_for(db, who, datetime.now(UTC) + timedelta(minutes=1))
        told["Sunday email"] = [line.text for line in lines]
    return told


def _changed(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {k: (before[k], after[k]) for k in before if before[k] != after[k]}


async def _downgrade(db, f) -> None:
    """Uma stays an editor on paper; Sam's plan no longer allows editors."""
    f.owner.subscription_tier = "plus"
    await db.commit()


@pytest.mark.parametrize("a_year_old", [False, True], ids=["new", "a year old"])
@pytest.mark.parametrize("who", ["viewer", "downgraded editor", "stranger", "signed out"])
async def test_a_private_entry_changes_nothing_for(client, db_session, f, who, a_year_old):
    if who == "downgraded editor":
        await _downgrade(db_session, f)
    person = {"viewer": f.mary, "downgraded editor": f.editor, "stranger": f.eve}.get(who)
    before = await _everything(client, db_session, f, person)
    await _add_entry(db_session, f, "just_us", a_year_old=a_year_old)
    assert _changed(before, await _everything(client, db_session, f, person)) == {}


async def test_the_same_questions_do_find_a_published_entry(client, db_session, f):
    """So the test above would notice: each of these gives such an entry away."""
    before = await _everything(client, db_session, f, f.mary)
    await _add_entry(db_session, f, "published")
    changed = _changed(before, await _everything(client, db_session, f, f.mary))
    assert {
        "/v1/bell {}",
        "/v1/diaries {}",
        "/v1/diaries/{diary_id}/entries {}",
        "/v1/diaries/{diary_id}/entries {'status': 'published'}",
        f"/v1/diaries/{{diary_id}}/entries {{'cursor': '{HIDDEN}'}}",
        "/v1/diaries/{diary_id}/entries/month {'month': '2026-12'}",
        "/v1/diaries/{diary_id}/entries/search {}",
        "/v1/entries/{entry_id} {}",
        "/v1/entries/{entry_id}/photo-imports {}",
        "/v1/entries/{entry_id}/photo-shares {}",  # 403 for what they can see
        "/v1/entries/{entry_id}/talk {}",
        "/v1/feed {}",
        "/v1/feed/summary {}",
        "/v1/people/{user_id}/avatar {}",
        "/v1/photos/{photo_id} {}",
        "/v1/photos/{photo_id} {'kind': 'original'}",
        "/v1/photos/{photo_id}/copy {}",
        "Sunday email",
    } <= changed.keys()


async def test_they_do_find_a_published_one_about_this_day_last_year(client, db_session, f):
    """What only an older entry gives away: a memory, its month and a photo added since."""
    before = await _everything(client, db_session, f, f.mary)
    await _add_entry(db_session, f, "published", a_year_old=True)
    after = await _everything(client, db_session, f, f.mary)
    assert {
        "/v1/diaries {}",
        "/v1/diaries/{diary_id}/entries/month {}",
        "/v1/diaries/{diary_id}/entries/search {}",
        "/v1/diaries/{diary_id}/on-this-day {}",
        "/v1/feed {}",
        "/v1/feed/on-this-day {}",
        "/v1/feed/summary {}",
    } <= _changed(before, after).keys()
    assert after["/v1/feed/summary {}"][1]["new_photo_entries"] == 1


@pytest.mark.parametrize("status", ["just_us", "draft", "in the trash"])
async def test_nothing_can_be_done_to_an_entry_they_cannot_see(client, db_session, f, status):
    """404 from every endpoint about an entry, never the 403 that says it is there."""
    await _add_entry(db_session, f, "published" if status == "in the trash" else status)
    if status == "in the trash":
        entry = await db_session.get(Entry, HIDDEN)
        entry.deleted_at = datetime.now(UTC)
        await db_session.commit()
    ids = {**PATH_IDS, "photo_id": f.photo_id}
    answers = {}
    for method, path in _routes(client):
        if "{entry_id}" not in path:
            continue
        r = await client.request(
            method,
            path.format(**ids),
            headers=auth(f.mary),
            json=BODIES.get((method, path)),
        )
        answers[f"{method} {path}"] = r.status_code
    assert len(answers) >= 20
    # 422 here means: add a body the endpoint accepts to BODIES.
    assert {k: v for k, v in answers.items() if v != 404} == {}
