"""Text the database can't store (a null character, half an emoji) is dropped, not a 500."""

from __future__ import annotations

import pytest

from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.talk_helpers import auth, published

BAD = r"Swim\u0000 day\ud83d"  # as JSON sends it
GOOD = "Swim day"


@pytest.mark.parametrize(
    ("method", "path", "body", "field"),
    [
        (
            "POST",
            "/v1/diaries/{diary}/entries",
            '{{"entry_date": "2026-05-01", "title": "{t}"}}',
            "title",
        ),
        ("PATCH", "/v1/entries/{entry}", '{{"body_markdown": "{t}"}}', "body_markdown"),
        ("POST", "/v1/entries/{published}/comments", '{{"body": "{t}"}}', "body"),
        ("PATCH", "/v1/diaries/{diary}", '{{"name": "{t}"}}', "name"),
        ("PATCH", "/v1/auth/me", '{{"display_name": "{t}"}}', "display_name"),
        (
            "POST",
            "/v1/diaries/{diary}/wish-lists",
            '{{"title": "{t}", "list_date": "2030-05-01"}}',
            "title",
        ),
        (
            "POST",
            "/v1/developer-messages",
            '{{"body": "{t}", "callback_email": "me@example.org"}}',
            None,
        ),
        (
            "POST",
            "/v1/diaries/{diary}/rules",
            '{{"name": "r", "condition": {{"op": "contains", "field": "title", "value": "{t}"}}}}',
            "condition",
        ),
    ],
)
async def test_text_the_database_cannot_store_is_dropped(
    client, db_session, method, path, body, field
):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    diary = await make_diary(db_session, owner=owner)
    entry = await make_entry(db_session, diary)
    shared = await published(db_session, diary)
    ids = {"diary": diary.id, "entry": entry.id, "published": shared.id}

    r = await client.request(
        method,
        path.format(**ids),
        content=body.format(t=BAD),
        headers={**auth(owner), "Content-Type": "application/json"},
    )

    assert r.status_code in (200, 201), r.text
    if field == "condition":
        assert r.json()[field]["value"] == GOOD
    elif field is not None:
        assert r.json()[field] == GOOD
