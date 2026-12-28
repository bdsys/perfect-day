"""Row 67: every way something is deleted, handed over or taken back is on the list."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.database import get_session_factory
from app.models import (
    AdminStatus,
    Diary,
    DiaryPermission,
    Entry,
    EntryPhoto,
    Invitation,
    Photo,
    PublicLink,
    User,
)
from app.services import admin_ops, erasing
from app.services.deletion_records import REPLAYING
from tests.fixtures.factories import make_diary, make_entry, make_photo, make_user
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.sharing_helpers import accept, invite, register, set_name, set_tier
from tests.integration.test_handover import _delete_account, _new_diary, _user

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def quiet(client):
    """The app's own engine and storage (client); drafts are not queued."""
    with patch("app.workers.tasks.generate_entry_draft"):
        yield


@pytest.fixture
def listed(sync_engine):
    """listed(subject, id): that subject's rows, oldest first; listed(): (subject, gone) of all."""

    def read(subject: str | None = None, subject_id=None):
        with sync_engine.connect() as c:
            rows = c.execute(sa.text("SELECT * FROM deletion_records ORDER BY seq")).all()
        if subject is None:
            return [(r.subject, r.gone) for r in rows]
        return [r for r in rows if r.subject == subject and str(r.subject_id) == str(subject_id)]

    return read


async def hourly() -> None:
    from app.workers.beat_tasks import _process_hard_deletes

    await _process_hard_deletes()


async def _make_due(email: str) -> None:
    async with get_session_factory()() as db:
        await db.execute(
            update(User)
            .where(User.email == email)
            .values(hard_delete_after=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()


async def _id(email: str) -> uuid.UUID:
    async with get_session_factory()() as db:
        return (await _user(db, email)).id


async def _family(client) -> tuple[dict, dict, str, uuid.UUID]:
    """An owner with a diary and one member: headers of both, the diary, the member's id."""
    owner = await register(client, "owner@example.com")
    await set_tier("owner@example.com", "family")
    await set_name("owner@example.com", "Sam")
    did = await _new_diary(client, owner)
    sent = await invite(client, owner, did, "member@example.com")
    member = await register(client, "member@example.com")
    assert (await accept(client, member, sent["token"])).status_code == 200
    return owner, member, did, await _id("member@example.com")


async def _entry(client, headers, did: str) -> str:
    r = await client.post(
        f"/v1/diaries/{did}/entries",
        json={"entry_date": date.today().isoformat(), "title": "Park", "body_markdown": "Swings."},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_everyday_use_writes_nothing(client, listed):
    owner, _, did, _ = await _family(client)
    eid = await _entry(client, owner, did)
    r = await client.patch(f"/v1/entries/{eid}", json={"title": "Pool"}, headers=owner)
    assert r.status_code == 200, r.text
    assert (await client.post(f"/v1/entries/{eid}/publish", headers=owner)).status_code == 200
    await upload_photo(client, owner, jpeg_with_exif())
    assert listed() == []


async def test_an_account_deleted_declined_and_taken_back(client, listed):
    owner, member, did, member_id = await _family(client)
    owner_id = await _id("owner@example.com")

    await _delete_account(client, owner, {did: member_id})
    r = await client.post(f"/v1/diaries/{did}/handover/decline", headers=member)
    assert r.status_code == 204, r.text
    r = await client.post(
        "/v1/auth/login", json={"email": "owner@example.com", "password": "Password1!"}
    )
    again = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.post("/v1/auth/account/restore", headers=again)).status_code == 204

    asked, back = listed("account", owner_id)
    assert asked.deleted_at and asked.hard_delete_after and not asked.gone
    assert (back.deleted_at, back.hard_delete_after, back.gone) == (None, None, False)
    assert [r.handover_to_user_id for r in listed("diary", did)] == [member_id, None]
    assert all(r.owner_user_id == owner_id for r in listed("diary", did))


async def test_a_diary_to_the_trash_and_back(client, listed):
    owner = await register(client, "owner@example.com")
    did = await _new_diary(client, owner)
    assert (await client.delete(f"/v1/diaries/{did}", headers=owner)).status_code == 200
    assert (await client.post(f"/v1/diaries/{did}/restore", headers=owner)).status_code == 200
    assert [r.deleted_at is not None for r in listed("diary", did)] == [True, False]
    assert [r.hard_delete_after is not None for r in listed("diary", did)] == [True, False]


async def test_an_entry_and_a_photo(client, listed):
    owner = await register(client, "owner@example.com")
    did = await _new_diary(client, owner)
    eid = await _entry(client, owner, did)
    pid = await upload_photo(client, owner, jpeg_with_exif())
    assert (await client.delete(f"/v1/entries/{eid}", headers=owner)).status_code in (200, 204)
    assert (await client.post(f"/v1/entries/{eid}/restore", headers=owner)).status_code == 200
    assert (await client.delete(f"/v1/photos/{pid}", headers=owner)).status_code == 204
    assert [r.deleted_at is not None for r in listed("entry", eid)] == [True, False]
    (photo,) = listed("photo", pid)
    assert photo.deleted_at is not None and not photo.gone


async def test_the_nightly_job_records_each_one_with_its_date(db_session, listed):
    from app.workers.erase import erase_deleted

    long_ago = datetime.now(UTC) - timedelta(days=100)
    diary = await make_diary(db_session, await make_user(db_session))
    owner = await db_session.get(User, diary.owner_user_id)
    entry = await make_entry(db_session, diary)
    photo = await make_photo(db_session, user=owner)
    entry.deleted_at = photo.deleted_at = long_ago
    await db_session.execute(delete(AdminStatus))
    db_session.add(AdminStatus(key=erasing.SINCE_KEY, value={"since": long_ago.isoformat()}))
    await db_session.commit()

    await erase_deleted()

    for kind, i in (("entry", entry.id), ("photo", photo.id)):
        assert [(r.gone, r.deleted_at) for r in listed(kind, i)] == [
            (False, long_ago),
            (True, long_ago),
        ]


async def test_an_erased_account_is_two_rows_not_thousands(client, db_session, listed):
    owner, _, did, member_id = await _family(client)
    owner_id = await _id("owner@example.com")
    other = await _new_diary(client, owner, "Other")
    user = await db_session.get(User, owner_id)
    for diary_id in (did, other):
        diary = await db_session.get(Diary, uuid.UUID(diary_id))
        for _ in range(10):
            entry = await make_entry(db_session, diary)
            photo = await make_photo(db_session, user=user)
            db_session.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
    await db_session.commit()
    await _delete_account(client, owner, {did: member_id})
    before = len(listed())
    await _make_due("owner@example.com")
    await hourly()

    # The due date moved, the diary handed over, the other diary and the account erased.
    assert sorted(listed()[before:]) == [
        ("account", False),
        ("account", True),
        ("diary", False),
        ("diary", True),
    ]
    assert listed("diary", did)[-1].owner_user_id == member_id
    assert listed("diary", other)[-1].gone and listed("account", owner_id)[-1].gone


async def test_a_double_dropped_at_a_hand_over_is_not_a_deletion(client, db_session, listed):
    """The new owner has the same Google photo: theirs stays on the entry. A restore that
    repeated this as a deletion would take the picture off it."""
    owner, member, did, member_id = await _family(client)
    entry = await make_entry(db_session, await db_session.get(Diary, uuid.UUID(did)))
    await make_photo(db_session, user=await db_session.get(User, member_id), source="google_photos")
    theirs = await make_photo(
        db_session,
        user=await db_session.get(User, await _id("owner@example.com")),
        source="google_photos",
    )
    await db_session.execute(
        update(Photo).where(Photo.source == "google_photos").values(external_id="same")
    )
    db_session.add(EntryPhoto(entry_id=entry.id, photo_id=theirs.id))
    await db_session.commit()
    await _delete_account(client, owner, {did: member_id})
    await _make_due("owner@example.com")
    await hourly()

    left = (await db_session.scalars(select(Photo.user_id))).all()
    assert left == [member_id]
    assert listed("photo", theirs.id) == []


async def test_the_admin_tools(client, sync_engine, listed):
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        user = admin_ops.create_user(db, email="a@example.com", password="x" * 12, tier="free")
        soft, hard = (admin_ops.create_diary(db, user, n, "UTC") for n in ("Soft", "Hard"))
        entries = [admin_ops.create_entry(db, soft, date.today(), None, None) for _ in range(3)]
        inside = admin_ops.create_entry(db, hard, date.today(), None, None)
        db.commit()
        admin_ops.soft_delete_entry(db, entries[0], now)
        admin_ops.hard_delete_entry(db, entries[1])
        admin_ops.soft_delete_diary(db, soft, now)
        admin_ops.mark_diary_for_hard_delete(db, hard, now)
        admin_ops.soft_delete_user(db, user, now)
        admin_ops.mark_user_for_hard_delete(db, user, now)
        db.commit()
        ids = [e.id for e in entries], inside.id, soft.id, hard.id, user.id
    (one, two, three), inside_id, soft_id, hard_id, user_id = ids

    assert [r.gone for r in listed("entry", one)][:1] == [False]
    assert [r.gone for r in listed("entry", two)] == [True]
    assert listed("entry", three)[-1].deleted_at == now  # a bulk update, row by row
    assert listed("entry", inside_id)[-1].deleted_at == now
    assert listed("diary", soft_id)[-1].hard_delete_after is None
    assert listed("diary", hard_id)[-1].hard_delete_after == now
    account = listed("account", user_id)
    assert [r.hard_delete_after for r in account] == [now + timedelta(days=7), now]
    assert [r.by_admin for r in account] == [True, True]


async def test_smoke_accounts_leave_one_row_each(sync_engine, listed):
    with Session(sync_engine) as db:
        user = admin_ops.create_user(
            db, email="smoke+1@example.com", password="x" * 12, tier="free"
        )
        diary = admin_ops.create_diary(db, user, "Smoke", "UTC")
        admin_ops.create_entry(db, diary, date.today(), None, None)
        db.commit()
        assert admin_ops.purge_smoke(db)[0] == 1
    assert sorted(listed()) == [("account", True), ("diary", True)]


async def test_what_the_database_does_by_itself_is_recorded_too(client, sync_engine, listed):
    """DELETE FROM users by hand: foreign keys clear the chosen recipient and drop the rest."""
    owner, _, did, member_id = await _family(client)
    await _delete_account(client, owner, {did: member_id})
    own = await _new_diary(client, await register(client, "third@example.com"))
    third = await _id("third@example.com")
    with sync_engine.begin() as c:
        c.execute(sa.text("DELETE FROM users WHERE id = ANY(:i)"), {"i": [member_id, third]})
    assert listed("diary", did)[-1].handover_to_user_id is None
    assert listed("diary", own)[-1].gone and listed("account", third)[-1].gone


async def test_access_that_was_ended(client, db_session, listed):
    owner, _, did, member_id = await _family(client)
    perm = await db_session.scalar(select(DiaryPermission))
    came_with = await db_session.scalar(select(Invitation.id))
    waiting = await invite(client, owner, did, "late@example.com")
    link = PublicLink(
        diary_id=uuid.UUID(did),
        kind="party",
        target_id=uuid.uuid4(),
        token_hash="h",  # noqa: S106
        token_encrypted=b"e",
    )
    db_session.add(link)
    await db_session.commit()

    r = await client.delete(f"/v1/diaries/{did}/permissions/{member_id}", headers=owner)
    assert r.status_code == 204
    r = await client.delete(f"/v1/diaries/{did}/invitations/{waiting['id']}", headers=owner)
    assert r.status_code == 204
    link.revoked_at = datetime.now(UTC)
    await db_session.commit()

    assert sorted(listed()) == [
        ("invitation", True),
        ("invitation", True),
        ("link", True),
        ("member", True),
    ]
    assert listed("member", perm.id) and listed("link", link.id)
    # The invitation they came in with must not let them in again.
    assert listed("invitation", came_with) and listed("invitation", waiting["id"])


async def test_undone_and_replayed_changes_leave_no_row(db_session, listed):
    user = await make_user(db_session)
    user_id = user.id
    away = update(User).where(User.id == user_id).values(deleted_at=datetime.now(UTC))
    back = update(User).where(User.id == user_id).values(deleted_at=None)

    await db_session.execute(away)
    await db_session.rollback()
    assert listed() == []

    await db_session.execute(REPLAYING)
    await db_session.execute(away)
    await db_session.commit()
    assert listed() == []

    await db_session.execute(back)  # the same connection's next transaction records again
    await db_session.commit()
    assert listed() == [("account", False)]


async def test_a_box_photo_added_to_a_diary_is_not_a_deletion(db_session, listed):
    """photo_shares.add_received drops the box copy once the diary has its own."""
    from app.services.deletion_records import GOES_WITH_IT

    photo = await make_photo(db_session, user=await make_user(db_session))
    await db_session.execute(GOES_WITH_IT)
    await db_session.execute(delete(Photo).where(Photo.id == photo.id))
    await db_session.commit()
    assert listed() == []


async def test_a_deleted_entry_row_in_the_orm_way(db_session, listed):
    entry = await make_entry(db_session, await make_diary(db_session, await make_user(db_session)))
    entry_id = entry.id
    await db_session.delete(entry)
    await db_session.commit()
    assert (await db_session.scalar(select(Entry.id))) is None
    assert [r.gone for r in listed("entry", entry_id)] == [True]
