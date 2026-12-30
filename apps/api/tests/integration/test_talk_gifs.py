"""Row 149: a GIF in a comment. The server keeps its short name and never calls KLIPY."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import EntryComment
from tests.integration.talk_helpers import auth, make_family

SLUG = "dancing-happy-dance-43"


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def post(client, f, body):
    return await client.post(f"/v1/entries/{f.entry.id}/comments", json=body, headers=auth(f.mary))


async def talk(client, f):
    return (await client.get(f"/v1/entries/{f.entry.id}/talk", headers=auth(f.owner))).json()


@pytest.mark.parametrize("words", ["", "  ", "So funny"])
async def test_a_gif_goes_with_or_without_words(client, f, words):
    r = await post(client, f, {"body": words, "gif_slug": SLUG})
    assert r.status_code == 201, r.text
    assert (r.json()["body"], r.json()["gif_slug"]) == (words.strip(), SLUG)
    assert [(c["body"], c["gif_slug"]) for c in (await talk(client, f))["comments"]] == [
        (words.strip(), SLUG)
    ]


async def test_words_alone_have_no_gif(client, f):
    assert (await post(client, f, {"body": "Hi"})).json()["gif_slug"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"body": ""},
        {"gif_slug": None},
        {"gif_slug": ""},
        {"gif_slug": "a/../b"},
        {"gif_slug": "https://static.klipy.com/x.gif"},
        {"gif_slug": "x" * 201},
        # Search's ending says what was searched for; the plain name doesn't.
        {"gif_slug": f"{SLUG}--k6Q7H0SRE"},
    ],
)
async def test_neither_words_nor_a_gif_or_a_wrong_name_is_422(client, db_session, f, body):
    assert (await post(client, f, body)).status_code == 422
    assert await db_session.scalar(select(func.count()).select_from(EntryComment)) == 0


async def test_the_key_comes_with_the_comments(client, f, monkeypatch):
    monkeypatch.setattr(get_settings(), "klipy_app_key", "")
    assert (await talk(client, f))["gif_key"] is None
    monkeypatch.setattr(get_settings(), "klipy_app_key", "a-key")
    assert (await talk(client, f))["gif_key"] == "a-key"
