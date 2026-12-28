"""Row 141: each small thing somebody takes back is on the list once, and nothing else is."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from sqlalchemy import delete, update

from app.models import (
    Diary,
    DiaryCalendarFilter,
    DiaryPermission,
    Entry,
    EntryPhoto,
    EntryReaction,
    Invitation,
    Photo,
    TakenBackRecord,
    User,
    UserAvatar,
)
from app.services import taken_back
from app.services.deletion_records import GOES_WITH_IT, REPLAYING, TAKEN_BACK_FIELDS
from tests.fixtures.factories import make_diary, make_entry, make_photo, make_user
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.sharing_helpers import set_name
from tests.integration.taken_back_helpers import one_of_everything, pair, take_back
from tests.integration.test_deletion_records import _entry, _family, _make_due, hourly
from tests.integration.test_handover import _delete_account

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def quiet(client):
    with (
        patch("app.workers.tasks.generate_entry_draft"),
        patch("app.workers.tasks.queue_location_refresh"),
    ):
        yield


@pytest.fixture
def listed(sync_engine):
    """(kind, id, state) of every record, oldest first."""

    def read():
        with sync_engine.connect() as c:
            rows = c.execute(sa.text("SELECT * FROM taken_back_records ORDER BY seq")).all()
        return [(r.subject, r.subject_id, r.state) for r in rows]

    return read


async def test_every_kind_is_recorded_once(db_session, listed):
    things = await one_of_everything(db_session)
    assert set(things) == set(taken_back.KINDS)  # a new kind belongs in the helper
    assert listed() == []

    await take_back(db_session, things)

    states = {"entry_hidden": "just_us", "member_viewer": "viewer"}
    wanted = [(kind, i, states.get(kind, "gone")) for kind, i in things.items()]
    assert sorted(listed()) == sorted(wanted)


@pytest.mark.parametrize("table", ["diaries", "users", "entries"])
async def test_what_goes_with_something_bigger_is_not_recorded(
    db_session, sync_engine, listed, table
):
    await one_of_everything(db_session)
    with sync_engine.begin() as c:
        c.execute(sa.text(f"DELETE FROM {table}"))  # noqa: S608
    assert listed() == []


async def test_an_erased_account_and_diary_write_none(client, db_session, listed):
    owner, _, did, member_id = await _family(client)
    entry = await make_entry(db_session, await db_session.get(Diary, uuid.UUID(did)))
    photo = await make_photo(db_session, user=await db_session.get(User, member_id))
    db_session.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
    await db_session.commit()
    await _delete_account(client, owner)
    await _make_due("owner@example.com")
    await hourly()
    assert await db_session.scalar(sa.select(sa.func.count()).select_from(Diary)) == 0
    assert listed() == []


async def test_a_doubled_photo_merged_at_a_hand_over_is_not_a_removal(client, db_session, listed):
    """Both copies are on the entry; the new owner's stays. Repeating the merge as a photo
    taken off would leave the entry without a picture after a restore."""
    owner, _, did, member_id = await _family(client)
    entry = await make_entry(db_session, await db_session.get(Diary, uuid.UUID(did)))
    owner_id = (await db_session.get(Diary, uuid.UUID(did))).owner_user_id
    for user_id in (owner_id, member_id):
        photo = await make_photo(
            db_session, user=await db_session.get(User, user_id), source="google_photos"
        )
        db_session.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
    await db_session.execute(update(Photo).values(external_id="same"))
    await db_session.commit()
    await _delete_account(client, owner, {did: member_id})
    await _make_due("owner@example.com")
    await hourly()
    links = await db_session.scalars(sa.select(EntryPhoto.entry_id))
    assert links.all() == [entry.id]
    assert listed() == []


async def test_everyday_use_writes_none(client, listed):
    owner, member, did, _ = await _family(client)
    await set_name("member@example.com", "Ben")  # talking needs a name
    eid = await _entry(client, owner, did)
    pid = await upload_photo(client, owner, jpeg_with_exif())

    say = f"/v1/entries/{eid}"
    for r in [
        await client.post(f"{say}/photos", json={"photo_id": pid}, headers=owner),
        await client.post(f"{say}/publish", headers=owner),
        await client.put(f"{say}/reaction", json={"kind": "like"}, headers=member),
        await client.put(f"{say}/reaction", json={"kind": "love"}, headers=member),
        await client.post(f"{say}/comments", json={"body": "Lovely"}, headers=member),
        await client.patch(
            f"/v1/diaries/{did}",
            json={"subject_relation": "child", "birth_date": "2024-05-01"},
            headers=owner,
        ),
        await client.patch("/v1/auth/me", json={"notify_comments": False}, headers=owner),
        # The trash stops the scanning; the diary's own record has that.
        await client.delete(f"/v1/diaries/{did}", headers=owner),
        await client.post(f"/v1/diaries/{did}/restore", headers=owner),
    ]:
        assert r.status_code in (200, 201, 204), r.text
    assert listed() == []


async def test_made_or_turned_on_again(client, listed):
    owner, member, did, member_id = await _family(client)
    await set_name("member@example.com", "Ben")
    eid = await _entry(client, owner, did)
    assert (await client.post(f"/v1/entries/{eid}/publish", headers=owner)).status_code == 200
    url = f"/v1/entries/{eid}/reaction"
    for _ in range(2):
        await client.put(url, json={"kind": "like"}, headers=member)
        await client.delete(url, headers=member)
    await client.put(url, json={"kind": "like"}, headers=member)
    for on in (False, True):
        r = await client.patch(f"/v1/diaries/{did}", json={"scan_enabled": on}, headers=owner)
        assert r.status_code == 200, r.text

    reaction = ("reaction", pair(eid, member_id))
    assert listed() == [
        (*reaction, "gone"),
        (*reaction, "back"),
        (*reaction, "gone"),
        (*reaction, "back"),
        ("scanning", uuid.UUID(did), "gone"),
        ("scanning", uuid.UUID(did), "back"),
    ]


async def test_who_an_entry_is_for(db_session, listed):
    """A record when it is hidden, and from then on one for every change."""
    entry = await make_entry(db_session, await make_diary(db_session, await make_user(db_session)))
    said = {"just_us": "just_us", "draft": "draft", "published": "back"}

    async def go(*states: str) -> list[str]:
        for state in states:
            entry.status = state
            await db_session.commit()
        return [s for *_, s in listed()]

    assert await go("just_us", "published") == []  # nobody could see it who can't now
    hidden = ["just_us", "published", "draft", "just_us", "published"]
    assert await go(*hidden) == [said[s] for s in hidden]
    entry.title = "Pool"
    await db_session.commit()
    assert {(k, i) for k, i, _ in listed()} == {("entry_hidden", entry.id)}
    assert len(listed()) == len(hidden)


async def test_who_may_only_look(client, db_session, listed):
    _, _, did, member_id = await _family(client)
    perm = await db_session.scalar(sa.select(DiaryPermission))
    sent = await db_session.scalar(sa.select(Invitation))

    async def go(role: str) -> None:
        perm.role = role
        await db_session.commit()

    await go("editor")
    assert listed() == []
    await go("viewer")
    await go("editor")
    member = ("member_viewer", perm.id)
    assert listed() == [(*member, "viewer"), (*member, "back")]
    # Invited as an editor: a night from before they said yes has that invitation.
    await db_session.execute(delete(TakenBackRecord))
    await db_session.execute(update(Invitation).values(role="editor"))
    await go("viewer")
    assert sorted(listed()) == sorted([(*member, "viewer"), ("member_viewer", sent.id, "viewer")])


@pytest.mark.parametrize("mark", [REPLAYING, GOES_WITH_IT])
async def test_hiding_in_a_replay_or_a_cascade_is_not_recorded(db_session, listed, mark):
    await one_of_everything(db_session)
    await db_session.execute(mark)
    await db_session.execute(update(Entry).values(status="draft"))
    await db_session.execute(update(DiaryPermission).values(role="viewer"))
    await db_session.commit()
    assert listed() == []


async def test_a_picture_swapped_worn_again_and_lost(db_session, listed):
    user = await make_user(db_session)
    one, two = [UserAvatar(user_id=user.id, s3_key=k, dek_ciphertext=b"d") for k in ("one", "two")]
    db_session.add_all([one, two])
    await db_session.commit()

    async def wear(key: str | None) -> None:
        user.avatar_s3_key = key
        await db_session.commit()

    for key in ("one", "two", "one"):
        await wear(key)
    assert sorted(listed()) == sorted(
        [
            ("picture_in_use", one.id, "gone"),
            ("picture_in_use", two.id, "gone"),
            ("picture_in_use", one.id, "back"),
        ]
    )

    # Its file was lost: nobody took it down, and an older backup may still have it.
    await db_session.execute(GOES_WITH_IT)
    await db_session.execute(update(User).values(avatar_s3_key=None))
    await db_session.execute(delete(UserAvatar).where(UserAvatar.s3_key == "one"))
    await db_session.commit()
    assert len(listed()) == 3


async def test_the_main_calendar_after_a_hand_over(db_session, listed):
    """Its row goes with the old owner's choice, so the diary reads the main calendar again."""
    diary = await make_diary(db_session, await make_user(db_session))
    row = DiaryCalendarFilter(diary_id=diary.id, google_calendar_id="primary")
    db_session.add(row)
    await db_session.flush()
    row.enabled = False
    await db_session.commit()
    await db_session.execute(GOES_WITH_IT)
    await db_session.execute(delete(DiaryCalendarFilter))
    await db_session.commit()
    assert [s for *_, s in listed()] == ["gone", "back"]


async def test_the_list_says_nothing_about_the_password(client, sync_engine, listed):
    from tests.integration.sharing_helpers import register

    await register(client, "ana@example.com")
    with sync_engine.begin() as c:
        c.execute(sa.text("UPDATE users SET password_hash = 'the-new-hash'"))
        row = c.execute(sa.text("SELECT * FROM taken_back_records")).one()
    assert "hash" not in str(dict(row._mapping))
    assert (row.subject, row.state) == ("password", "gone")
    # A Google-only account that gets a password has nothing old to stop.
    with sync_engine.begin() as c:
        c.execute(sa.text("DELETE FROM taken_back_records"))
        c.execute(sa.text("UPDATE users SET password_hash = NULL"))
        c.execute(sa.text("DELETE FROM taken_back_records"))
        c.execute(sa.text("UPDATE users SET password_hash = 'first'"))
    assert listed() == []


async def test_a_replay_and_an_undone_change_write_none(db_session, listed):
    things = await one_of_everything(db_session)
    await db_session.execute(delete(EntryReaction))
    await db_session.rollback()
    await db_session.execute(REPLAYING)
    await take_back(db_session, things)
    assert listed() == []


async def test_the_clean_up(db_session, listed):
    now = datetime.now(UTC)
    old, recent = now - taken_back.KEEP - timedelta(days=1), now - timedelta(days=1)
    ids = [uuid.uuid4() for _ in range(5)]
    hidden, viewer = uuid.uuid4(), uuid.uuid4()
    for subject, i, at in [
        ("entry_hidden", hidden, old),
        ("entry_hidden", hidden, old),
        ("member_viewer", viewer, old),
        ("comment", ids[0], old),
        ("comment", ids[1], recent),
        ("password", ids[2], old),
        ("password", ids[3], old),
        ("password", ids[3], recent),
        ("from_a_later_release", ids[4], old),
    ]:
        db_session.add(TakenBackRecord(subject=subject, subject_id=i, state="gone", at=at))
        await db_session.commit()

    assert await taken_back.prune(db_session, now) == 3
    await db_session.commit()

    assert [(s, i) for s, i, _ in listed()] == [
        ("entry_hidden", hidden),  # still hidden, and shared again it must be able to say so
        ("member_viewer", viewer),
        ("comment", ids[1]),
        ("password", ids[2]),  # nobody knows how old a night may be; there are few of these
        ("password", ids[3]),
        ("from_a_later_release", ids[4]),
    ]
    assert await taken_back.prune(db_session, now) == 0


async def test_the_table_and_the_file_have_the_same_columns():
    assert list(TAKEN_BACK_FIELDS) == [c.name for c in TakenBackRecord.__table__.columns]
