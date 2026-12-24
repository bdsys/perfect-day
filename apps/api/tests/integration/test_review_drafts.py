"""The waiting drafts in one list, and publishing only what the person has read."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models import DiaryPermission, Entry, Invitation, User
from app.services.ai_draft_jobs import add_job, mark_started
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)


@pytest.fixture(autouse=True)
def _wired(client: AsyncClient):
    """Point the app's sessions at the test database."""


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _join(db: AsyncSession, diary, user: User, role: str) -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role))
    await db.commit()


async def _invite(db: AsyncSession, diary, email: str, *, days: int = 7) -> None:
    db.add(
        Invitation(
            diary_id=diary.id,
            invited_email=email,
            role="viewer",
            token=uuid.uuid4().hex,
            expires_at=datetime.now(UTC) + timedelta(days=days),
        )
    )
    await db.commit()


async def _drafts(client: AsyncClient, diary, user: User, **params) -> dict:
    r = await client.get(f"/v1/diaries/{diary.id}/drafts", headers=_auth(user), params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def _publish(client: AsyncClient, user: User, entry_id, version: str | None):
    return await client.post(
        f"/v1/entries/{entry_id}/publish", headers=_auth(user), json={"version": version}
    )


async def _status(db: AsyncSession, entry: Entry) -> tuple[str, bool]:
    await db.refresh(entry)
    return entry.status, entry.deleted_at is not None


# --- the list ---------------------------------------------------------------------------


async def test_lists_live_drafts_oldest_day_first(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    late = await make_entry(db_session, diary, date(2026, 12, 3), title="Late")
    early = await make_entry(db_session, diary, date(2026, 12, 1), title="Early")
    await make_entry(db_session, diary, date(2026, 12, 2), status="published")
    trashed = await make_entry(db_session, diary, date(2026, 12, 2))
    trashed.deleted_at = datetime.now(UTC)
    await db_session.commit()
    elsewhere = await make_diary(db_session, owner, name="Other")
    await make_entry(db_session, elsewhere, date(2026, 11, 1))

    got = await _drafts(client, diary, owner)
    assert [e["id"] for e in got["entries"]] == [str(early.id), str(late.id)]
    assert got["next_cursor"] is None
    assert got["temperature_unit"] == "F"
    assert got["plan"]["read_only"] is False
    assert all(e["can_edit"] and e["review_version"] for e in got["entries"])


async def test_pages_without_gaps_or_repeats(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    same_day = date(2026, 12, 1)
    ids = [str((await make_entry(db_session, diary, same_day)).id) for _ in range(5)]
    seen: list[str] = []
    cursor = None
    for _ in range(3):
        page = await _drafts(
            client, diary, owner, limit=2, **({"cursor": cursor} if cursor else {})
        )
        seen += [e["id"] for e in page["entries"]]
        cursor = page["next_cursor"]
        if cursor:
            # The last one shown is published before the next page is asked for.
            published = await _publish(client, owner, cursor, page["entries"][-1]["review_version"])
            assert published.status_code == 200
    assert seen == ids
    assert cursor is None


async def test_unknown_cursor_is_refused(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    other = await make_entry(db_session, await make_diary(db_session, owner, name="Other"))
    r = await client.get(
        f"/v1/diaries/{diary.id}/drafts", headers=_auth(owner), params={"cursor": str(other.id)}
    )
    assert r.status_code == 400


async def test_says_which_are_being_written(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    writing = await make_entry(db_session, diary, date(2026, 12, 1), body_markdown=None)
    ready = await make_entry(db_session, diary, date(2026, 12, 2))
    job = await add_job(db_session, writing.id)
    await mark_started(db_session, job, writing.id)
    await db_session.commit()
    got = await _drafts(client, diary, owner)
    assert {e["id"]: e["ai_status"] for e in got["entries"]} == {
        str(writing.id): "writing",
        str(ready.id): None,
    }


async def test_query_count_does_not_grow(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)

    async def add_draft() -> None:
        entry = await make_entry(db_session, diary)
        photo = await make_photo(db_session, user=owner)
        await make_entry_photo(db_session, entry=entry, photo=photo)
        await db_session.commit()

    async def count() -> int:
        from app.core.database import get_engine

        n = 0

        def on_query(*_args) -> None:
            nonlocal n
            n += 1

        sync = get_engine().sync_engine
        event.listen(sync, "before_cursor_execute", on_query)
        try:
            await _drafts(client, diary, owner)
        finally:
            event.remove(sync, "before_cursor_execute", on_query)
        return n

    await add_draft()
    one = await count()
    assert one > 0
    for _ in range(4):
        await add_draft()
    assert await count() == one


# --- who may open it --------------------------------------------------------------------


async def test_viewer_stranger_and_downgraded_editor_get_404(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session, subscription_tier="family")
    viewer, editor, stranger = [await make_user(db_session) for _ in range(3)]
    diary = await make_diary(db_session, owner)
    await make_entry(db_session, diary)
    await _join(db_session, diary, viewer, "viewer")
    await _join(db_session, diary, editor, "editor")
    url = f"/v1/diaries/{diary.id}/drafts"

    assert (await client.get(url, headers=_auth(editor))).status_code == 200
    viewer_r = await client.get(url, headers=_auth(viewer))
    stranger_r = await client.get(url, headers=_auth(stranger))
    assert (viewer_r.status_code, stranger_r.status_code) == (404, 404)
    assert viewer_r.json()["error"]["message"] == stranger_r.json()["error"]["message"]

    owner.subscription_tier = "free"  # editors need Family: this one now only views
    await db_session.commit()
    assert (await client.get(url, headers=_auth(editor))).status_code == 404
    assert (await client.get(url)).status_code == 401


# --- who will see it --------------------------------------------------------------------


async def test_audience_nobody_invited(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _invite(db_session, diary, "late@example.com", days=-1)  # expired: can't be used
    got = await _drafts(client, diary, owner)
    assert got["audience"] == {"people": 0, "names": [], "invited": 0}


async def test_audience_names_for_the_owner_a_number_for_an_editor(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session, display_name="Olive", subscription_tier="family")
    ben = await make_user(db_session, display_name="Ben")
    ana = await make_user(db_session, display_name=" Ana ")
    unnamed = await make_user(db_session, email="unnamed@example.com")
    diary = await make_diary(db_session, owner)
    await _join(db_session, diary, ben, "editor")
    await _join(db_session, diary, ana, "viewer")
    await _join(db_session, diary, unnamed, "viewer")
    await _invite(db_session, diary, "soon@example.com")

    got = await client.get(f"/v1/diaries/{diary.id}/drafts", headers=_auth(owner))
    assert got.json()["audience"] == {"people": 3, "names": ["Ana", "Ben"], "invited": 1}
    assert "@" not in got.text

    # The owner, Ana and the unnamed one: not themselves, and no names or invitations.
    got = await client.get(f"/v1/diaries/{diary.id}/drafts", headers=_auth(ben))
    assert got.json()["audience"] == {"people": 3, "names": [], "invited": 0}
    for private in ("@", "Olive", "Ana"):
        assert private not in got.text


# --- publishing only what was read ------------------------------------------------------


async def test_publish_with_the_version_on_screen(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    version = (await _drafts(client, diary, owner))["entries"][0]["review_version"]
    r = await _publish(client, owner, entry.id, version)
    assert r.status_code == 200
    assert r.json()["status"] == "published"
    assert r.json()["review_version"] is None  # nothing left to review


async def test_publish_without_a_version_still_works(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    entry = await make_entry(db_session, await make_diary(db_session, owner))
    r = await client.post(f"/v1/entries/{entry.id}/publish", headers=_auth(owner))
    assert r.status_code == 200


async def _change_story(db: AsyncSession, entry: Entry, owner: User) -> None:
    entry.body_markdown = "Words nobody read."


async def _change_title(db: AsyncSession, entry: Entry, owner: User) -> None:
    entry.title = "Another title"


async def _change_day(db: AsyncSession, entry: Entry, owner: User) -> None:
    entry.entry_date = entry.entry_date + timedelta(days=1)


async def _change_warning(db: AsyncSession, entry: Entry, owner: User) -> None:
    entry.flagged_tokens = ["Zoo"]


async def _change_suggestion(db: AsyncSession, entry: Entry, owner: User) -> None:
    entry.suggested_body_markdown = "A version nobody read."


async def _change_photos(db: AsyncSession, entry: Entry, owner: User) -> None:
    await make_entry_photo(db, entry=entry, photo=await make_photo(db, user=owner))


@pytest.mark.parametrize(
    "change",
    [
        _change_story,
        _change_title,
        _change_day,
        _change_warning,
        _change_suggestion,
        _change_photos,
    ],
)
async def test_publish_refused_when_the_draft_changed(
    client: AsyncClient, db_session: AsyncSession, change
):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    version = (await _drafts(client, diary, owner))["entries"][0]["review_version"]
    await change(db_session, entry, owner)
    await db_session.commit()

    r = await _publish(client, owner, entry.id, version)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "draft_changed"
    assert await _status(db_session, entry) == ("draft", False)

    fresh = (await _drafts(client, diary, owner))["entries"][0]["review_version"]
    assert (await _publish(client, owner, entry.id, fresh)).status_code == 200


async def test_place_and_weather_do_not_count_as_a_change(
    client: AsyncClient, db_session: AsyncSession
):
    # The worker fills these in by itself shortly after a draft is made.
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    version = (await _drafts(client, diary, owner))["entries"][0]["review_version"]
    entry.location_name, entry.lat, entry.lon = "Everett, Washington", 47.9, -122.2
    entry.location_source = "home"
    entry.updated_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _publish(client, owner, entry.id, version)).status_code == 200


async def test_every_answer_carries_the_same_version(client: AsyncClient, db_session: AsyncSession):
    """The page takes a card's version from the list, a single read, an undo or a suggestion."""
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    for _ in range(3):
        await make_entry_photo(
            db_session, entry=entry, photo=await make_photo(db_session, user=owner)
        )
    await db_session.commit()
    listed = (await _drafts(client, diary, owner))["entries"][0]["review_version"]
    single = await client.get(f"/v1/entries/{entry.id}", headers=_auth(owner))
    await client.delete(f"/v1/entries/{entry.id}", headers=_auth(owner))
    restored = await client.post(f"/v1/entries/{entry.id}/restore", headers=_auth(owner))
    assert single.json()["review_version"] == listed == restored.json()["review_version"]


async def test_viewers_get_no_version(client: AsyncClient, db_session: AsyncSession):
    owner, viewer = await make_user(db_session), await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary, status="published")
    await _join(db_session, diary, viewer, "viewer")
    r = await client.get(f"/v1/entries/{entry.id}", headers=_auth(viewer))
    assert r.status_code == 200
    assert "review_version" not in r.json()  # nor any other field that isn't theirs


# --- "Not this one" ---------------------------------------------------------------------


async def test_not_this_one_and_undo(client: AsyncClient, db_session: AsyncSession):
    owner = await make_user(db_session)
    entry = await make_entry(db_session, await make_diary(db_session, owner))
    url = f"/v1/entries/{entry.id}"
    r = await client.delete(url, headers=_auth(owner), params={"only_draft": "true"})
    assert r.status_code == 204
    assert await _status(db_session, entry) == ("draft", True)
    assert (await client.post(f"{url}/restore", headers=_auth(owner))).status_code == 200
    assert await _status(db_session, entry) == ("draft", False)


async def test_not_this_one_leaves_a_published_entry_alone(
    client: AsyncClient, db_session: AsyncSession
):
    # A co-parent published it while this list was open: the family keeps it.
    owner = await make_user(db_session)
    entry = await make_entry(db_session, await make_diary(db_session, owner), status="published")
    url = f"/v1/entries/{entry.id}"
    r = await client.delete(url, headers=_auth(owner), params={"only_draft": "true"})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "not_a_draft"
    assert await _status(db_session, entry) == ("published", False)
    assert (await client.delete(url, headers=_auth(owner))).status_code == 204  # Delete still does
