"""The child's birth date (owner only) and the age it puts on entries (everyone)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from structlog.testing import capture_logs

from app.core.security import create_access_token
from app.models import Diary, DiaryPermission, Entry
from tests.fixtures.factories import make_diary, make_entry, make_user

BORN = "2023-03-14"


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


@pytest.fixture
async def family(client, db_session):
    """An owner, an editor, a viewer, and a child's diary with one published entry."""
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    editor = await make_user(db_session, display_name="Mary")
    viewer = await make_user(db_session, display_name="Jo")
    diary = await make_diary(db_session, owner)
    diary.subject_relation = "child"
    diary.birth_date = date.fromisoformat(BORN)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=editor.id, role="editor"))
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
    entry = await make_entry(db_session, diary, entry_date=date(2026, 5, 16), status="published")
    entry.published_at = datetime.now(UTC)
    await db_session.commit()
    return owner, editor, viewer, diary, entry


async def _stored(db, diary_id) -> date | None:
    row = await db.get(Diary, uuid.UUID(str(diary_id)), populate_existing=True)
    return row.birth_date


async def test_everyone_sees_the_age_and_only_the_owner_the_date(client, family):
    owner, editor, viewer, diary, entry = family
    for user in (owner, editor, viewer):
        r = await client.get(f"/v1/entries/{entry.id}", headers=_auth(user))
        assert r.json()["child_age"] == "3 years, 2 months"
        assert BORN not in r.text
        r = await client.get(f"/v1/diaries/{diary.id}/entries", headers=_auth(user))
        assert [e["child_age"] for e in r.json()] == ["3 years, 2 months"]
        assert BORN not in r.text
    for user in (editor, viewer):
        r = await client.get("/v1/feed", headers=_auth(user))
        assert [e["child_age"] for e in r.json()["entries"]] == ["3 years, 2 months"]
        assert BORN not in r.text
        for path in ("/v1/diaries", f"/v1/diaries/{diary.id}"):
            r = await client.get(path, headers=_auth(user))
            assert r.status_code == 200
            assert BORN not in r.text
    mine = await client.get(f"/v1/diaries/{diary.id}", headers=_auth(owner))
    assert mine.json()["birth_date"] == BORN


async def test_the_age_follows_the_entrys_date_through_every_answer(client, family):
    _, editor, _, _, entry = family
    url, headers = f"/v1/entries/{entry.id}", _auth(editor)

    async def age(**dates) -> str | None:
        r = await client.patch(url, headers=headers, json=dates)
        assert r.status_code == 200, r.text
        return r.json()["child_age"]

    assert await age(entry_date="2024-03-14") == "1st birthday today"
    assert await age(entry_date="2024-03-12", entry_end_date="2024-03-16") == "1st birthday"
    assert await age(entry_date="2023-03-01", entry_end_date=None) is None  # before the birth
    assert await age(entry_date="2023-03-14") == "Born today"
    # The page keeps whatever these answer with.
    r = await client.post(f"{url}/unpublish", headers=headers)
    assert r.json()["child_age"] == "Born today"
    r = await client.post(f"{url}/publish", headers=headers)
    assert r.json()["child_age"] == "Born today"


async def test_no_birth_date_changes_nothing(client, db_session, family):
    owner, _, viewer, diary, entry = family
    r = await client.patch(
        f"/v1/diaries/{diary.id}", headers=_auth(owner), json={"birth_date": None}
    )
    assert r.json()["birth_date"] is None
    assert await _stored(db_session, diary.id) is None
    r = await client.get(f"/v1/entries/{entry.id}", headers=_auth(viewer))
    assert r.json()["child_age"] is None
    r = await client.get("/v1/feed", headers=_auth(viewer))
    assert r.json()["entries"][0]["child_age"] is None


async def test_create_with_and_without(client, db_session):
    owner = await make_user(db_session, subscription_tier="family")
    body = {"name": "D", "timezone": "UTC", "subject_relation": "child"}
    r = await client.post("/v1/diaries", headers=_auth(owner), json=body)
    assert (r.status_code, r.json()["birth_date"]) == (201, None)
    r = await client.post("/v1/diaries", headers=_auth(owner), json={**body, "birth_date": BORN})
    assert (r.status_code, r.json()["birth_date"]) == (201, BORN)


async def test_refused_dates(client, db_session, family):
    owner, _, _, diary, _ = family
    headers, url = _auth(owner), f"/v1/diaries/{diary.id}"
    # Two days on is tomorrow or later in every time zone.
    future = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    new = {"name": "D", "timezone": "UTC", "subject_relation": "child"}
    for value, reason in ((future, "birth_date_in_future"), ("0203-03-14", "birth_date_too_old")):
        for r in (
            await client.patch(url, headers=headers, json={"birth_date": value}),
            await client.post("/v1/diaries", headers=headers, json={**new, "birth_date": value}),
        ):
            assert (r.status_code, r.json()["error"]["message"]) == (422, reason)
            assert value not in r.text
    r = await client.patch(url, headers=headers, json={"birth_date": "2023-02-30"})
    assert r.status_code == 422
    assert await _stored(db_session, diary.id) == date.fromisoformat(BORN)


async def test_only_for_a_diary_about_a_child(client, db_session, family):
    owner, _, viewer, diary, entry = family
    headers, url = _auth(owner), f"/v1/diaries/{diary.id}"
    both = {"subject_relation": "family", "birth_date": BORN}
    r = await client.patch(url, headers=headers, json=both)
    assert (r.status_code, r.json()["error"]["message"]) == (422, "birth_date_needs_child")
    r = await client.post(
        "/v1/diaries", headers=headers, json={"name": "D", "timezone": "UTC", **both}
    )
    assert r.status_code == 422
    assert await _stored(db_session, diary.id) == date.fromisoformat(BORN)

    # The diary turns out to be about someone else: the date isn't kept.
    r = await client.patch(url, headers=headers, json={"subject_relation": "other_person"})
    assert r.status_code == 200
    assert await _stored(db_session, diary.id) is None
    r = await client.get(f"/v1/entries/{entry.id}", headers=_auth(viewer))
    assert r.json()["child_age"] is None


async def test_members_cannot_set_it(client, db_session, family):
    _, editor, viewer, diary, _ = family
    for user in (editor, viewer):
        r = await client.patch(
            f"/v1/diaries/{diary.id}", headers=_auth(user), json={"birth_date": "2020-01-01"}
        )
        assert r.status_code == 403
    assert await _stored(db_session, diary.id) == date.fromisoformat(BORN)


async def test_a_new_owner_gets_it_with_the_diary(client, db_session, family):
    from app.workers.handover import transfer_chosen_diaries

    owner, editor, _, diary, _ = family
    diary.handover_to_user_id = editor.id
    await db_session.commit()
    assert await transfer_chosen_diaries(owner.id) == [diary.id]
    r = await client.get(f"/v1/diaries/{diary.id}", headers=_auth(editor))
    assert (r.json()["role"], r.json()["birth_date"]) == ("owner", BORN)


async def test_the_trash_keeps_it_and_restoring_brings_it_back(client, family):
    owner, _, _, diary, _ = family
    headers = _auth(owner)
    assert (await client.delete(f"/v1/diaries/{diary.id}", headers=headers)).status_code == 200
    r = await client.get(f"/v1/diaries/{diary.id}/entries/trash", headers=headers)
    assert r.status_code == 200
    r = await client.post(f"/v1/diaries/{diary.id}/restore", headers=headers)
    assert r.json()["birth_date"] == BORN


async def test_a_deleted_entry_in_the_trash_has_its_age(client, db_session, family):
    owner, _, _, diary, entry = family
    row = await db_session.get(Entry, entry.id)
    row.deleted_at = datetime.now(UTC)
    await db_session.commit()
    r = await client.get(f"/v1/diaries/{diary.id}/entries/trash", headers=_auth(owner))
    assert [e["child_age"] for e in r.json()] == ["3 years, 2 months"]


async def test_a_save_logs_neither_the_date_nor_the_age(client, family, caplog):
    owner, _, _, diary, entry = family
    headers = _auth(owner)
    with capture_logs() as logs, caplog.at_level(logging.INFO):
        for value in ("2022-07-09", "0203-07-09"):
            await client.patch(
                f"/v1/diaries/{diary.id}", headers=headers, json={"birth_date": value}
            )
        await client.get(f"/v1/entries/{entry.id}", headers=headers)
    app_lines = [r.getMessage() for r in caplog.records if not r.name.startswith("sqlalchemy")]
    text = repr(logs) + "\n".join(app_lines)
    for secret in ("07-09", "(2022, 7, 9)", "3 years"):
        assert secret not in text
