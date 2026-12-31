"""Row 141: small things people took back, and old passwords, after a real restore.

The dump, the restore and the list are those of test_deletion_replay.py."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import delete, func, select, update

from app.models import (
    CommentReaction,
    Diary,
    DiaryCalendarFilter,
    Entry,
    EntryComment,
    EntryReaction,
    GuestPhoto,
    GuestPhotoSender,
    Invitation,
    Party,
    TakenBackRecord,
    User,
    UserAvatar,
)
from app.services import deletion_replay as replay
from app.services import taken_back
from tests.fixtures.factories import make_diary, make_user
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.sharing_helpers import accept, invite, register
from tests.integration.taken_back_helpers import one_of_everything, take_back
from tests.integration.test_deletion_replay import (  # noqa: F401 - backup, quiet: fixtures
    _entry,
    backup,
    get,
    person,
    quiet,
    session,
    sign_in,
    user_id,
)
from tests.integration.test_google_takeover import _google
from tests.integration.test_handover import _entry_with_photo, _new_diary
from tests.integration.test_password_reset import NEW_PASSWORD, RESET_URL, _token_for

pytestmark = pytest.mark.asyncio

OLD_PASSWORD = "Password1!"  # noqa: S105


async def there(things: dict[str, uuid.UUID]) -> set[str]:
    """The kinds whose one thing is as it was before somebody took it back."""
    async with session() as db:
        return {k for k, i in things.items() if await taken_back.KINDS[k].there(db, {i})}


async def login(client, name: str, password: str) -> int:
    client.cookies.clear()
    r = await client.post(
        "/v1/auth/login", json={"email": f"{name}@example.com", "password": password}
    )
    return r.status_code


async def new_password(client, name: str, password: str = NEW_PASSWORD) -> None:
    async with session() as db:
        token = await _token_for(client, db, f"{name}@example.com")
    r = await client.post(RESET_URL, json={"token": token, "password": password})
    assert r.status_code == 200, r.text
    client.cookies.clear()


async def small(kind: str) -> list[str]:
    async with session() as db:
        rows = await db.scalars(
            select(TakenBackRecord.state)
            .where(TakenBackRecord.subject == kind)
            .order_by(TakenBackRecord.seq)
        )
        return list(rows)


# ---------------------------------------------------------------------------
# Every kind
# ---------------------------------------------------------------------------


async def test_everything_taken_back_is_taken_back_again(client, backup):  # noqa: F811
    async with session() as db:
        things = await one_of_everything(db)
    assert await there(things) == set(taken_back.KINDS)
    backup.night()
    async with session() as db:
        await take_back(db, things)
    await backup.save_list()

    backup.load()
    assert await there(things) == set(taken_back.KINDS)  # the problem
    plan = await backup.plan()
    async with session() as db:
        shown = await replay.preview(db, plan, datetime.now(UTC))
    assert shown.counts == {kind.label: 1 for kind in taken_back.KINDS.values()}
    await backup.apply()
    async with session() as db:
        assert not any((await replay.still_active(db)).values())
    assert not any((await replay.finish()).values())

    # A password can't be told from another by looking.
    assert await there(things) == {"password", "invitation_link"}
    # What it hangs on is still there.
    async with session() as db:
        for model, left in ((Party, 1), (UserAvatar, 1), (Entry, 1), (Diary, 1), (User, 2)):
            assert await db.scalar(select(func.count()).select_from(model)) == left


async def test_doing_it_twice_changes_nothing(client, backup):  # noqa: F811
    async with session() as db:
        things = await one_of_everything(db)
    backup.night()
    async with session() as db:
        await take_back(db, things)
    await backup.save_list()
    backup.load()

    async def state():
        async with session() as db:
            users = await db.execute(select(User.password_hash, User.updated_at))
            links = await db.execute(select(Invitation.token, Invitation.expires_at))
            ids = await db.scalars(select(TakenBackRecord.id).order_by(TakenBackRecord.seq))
            return sorted(map(str, users)), links.all(), ids.all()

    await backup.apply()
    once = await state()
    plan = await backup.apply()
    assert plan.small.missing == [] and await state() == once
    assert len(once[2]) == len(things)


async def test_what_was_made_or_used_after_the_night_is_left_alone(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    eid = await _entry(client, a, did)
    assert (await client.post(f"/v1/entries/{eid}/publish", headers=a)).status_code == 200
    url = f"/v1/entries/{eid}"

    async def say(text: str, to: str | None = None) -> str:
        said = {"body": text, "reply_to": to}
        r = await client.post(f"{url}/comments", json=said, headers=a)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    goes, stays = await say("Goes"), await say("Stays")
    under = await say("Goes along", goes)
    liked = [f"{url}/comments/{said}/reaction" for said in (goes, under, stays)]
    for it in liked:
        await client.put(it, json={"kind": "like"}, headers=a)
    await client.put(f"{url}/reaction", json={"kind": "like"}, headers=a)
    await client.patch(f"/v1/diaries/{did}", json={"scan_enabled": False}, headers=a)
    backup.night()  # that night: she likes it, and the diary isn't scanned
    assert (await client.delete(f"{url}/comments/{goes}", headers=a)).status_code == 204
    await client.delete(f"{url}/reaction", headers=a)
    await client.put(f"{url}/reaction", json={"kind": "love"}, headers=a)  # and again
    assert (await client.delete(liked[-1], headers=a)).status_code == 200
    await client.patch(f"/v1/diaries/{did}", json={"scan_enabled": True}, headers=a)
    await client.patch(f"/v1/diaries/{did}", json={"scan_enabled": False}, headers=a)
    await client.patch(f"/v1/diaries/{did}", json={"scan_enabled": True}, headers=a)

    await backup.restore()

    assert await get(EntryComment, goes) is None and await get(EntryComment, stays) is not None
    async with session() as db:  # there again, as that night had it
        assert (await db.scalars(select(EntryReaction.kind))).all() == ["like"]
        assert (await db.scalars(select(CommentReaction.kind))).all() == []
    assert await get(EntryComment, under) is None
    # "Off" was that night's; the list only ever takes away.
    assert (await get(Diary, did)).scan_enabled is False


async def test_a_second_restore_of_an_even_older_night(client, backup):  # noqa: F811
    """The list of the first restore holds what it repeated, so the second does too."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    eid = await _entry(client, a, did)
    await client.post(f"/v1/entries/{eid}/publish", headers=a)
    r = await client.post(f"/v1/entries/{eid}/comments", json={"body": "Goes"}, headers=a)
    backup.night()
    await client.delete(f"/v1/entries/{eid}/comments/{r.json()['id']}", headers=a)
    await backup.restore()
    backup.files.clear()
    await backup.restore()
    assert await get(EntryComment, r.json()["id"]) is None


# ---------------------------------------------------------------------------
# Passwords and links
# ---------------------------------------------------------------------------


async def test_a_password_changed_after_the_night_does_not_come_back(
    client,
    backup,  # noqa: F811
):
    await person(client, "ana")
    await person(client, "ben")
    backup.night()
    await new_password(client, "ana")
    async with session() as db:
        hashed = await db.scalar(select(User.password_hash).where(User.email == "ana@example.com"))
    await backup.save_list()
    assert hashed.encode() not in backup.files[0]

    backup.load()
    assert await login(client, "ana", OLD_PASSWORD) == 200  # the problem
    plan = await backup.plan()
    async with session() as db:
        shown = await replay.preview(db, plan, datetime.now(UTC))
    assert any("must choose a new one: Ana, ana@example.com" in line for line in shown.lines)
    await backup.apply()
    assert not any((await replay.finish()).values())

    assert await login(client, "ana", OLD_PASSWORD) == 401
    assert await login(client, "ana", NEW_PASSWORD) == 401  # that night never knew it
    assert await login(client, "ben", OLD_PASSWORD) == 200
    # "Forgot password" is the way in, and what they choose then counts next time too.
    await new_password(client, "ana", "A-third-password-7")
    assert await login(client, "ana", "A-third-password-7") == 200
    backup.files.clear()
    await backup.restore()
    assert await login(client, "ana", OLD_PASSWORD) == 401


async def test_an_address_that_was_not_confirmed_is_not_locked_out(
    client,
    backup,  # noqa: F811
):
    """Somebody signed up with Mum's address; she took the account over with Google. After a
    restore their password doesn't work, and she can take it over again."""
    r = await client.post(
        "/v1/auth/register",
        json={"ai_agreement": True, "email": "mum@example.com", "password": OLD_PASSWORD},
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    backup.night()
    info = {"sub": "g-mum", "email": "mum@example.com", "email_verified": True, "name": "Mum"}
    assert (await _google(client, info)).status_code == 200

    await backup.restore()

    assert await login(client, "mum", OLD_PASSWORD) == 401
    assert (await get(User, await user_id("mum@example.com"))).email_verified_at is None
    r = await _google(client, info)
    assert r.status_code == 200, r.text
    # And without Google: the reset link proves the address.
    await backup.restore()
    await new_password(client, "mum")
    assert await login(client, "mum", NEW_PASSWORD) == 200


async def test_a_replaced_invitation_link_does_not_work_again(client, backup):  # noqa: F811
    a, b = await person(client, "ana"), await person(client, "ben")
    did = await _new_diary(client, a)
    sent = await invite(client, a, did, "ben@example.com")
    other = await invite(client, a, did, "cleo@example.com")
    backup.night()
    url = f"/v1/diaries/{did}/invitations/{sent['id']}"
    r = await client.post(f"{url}/new-link", headers=a)
    assert r.status_code == 200, r.text

    await backup.restore()

    b = await sign_in(client, "ben")
    assert (await accept(client, b, sent["token"])).status_code == 404
    # The owner sees it has run out, and can send a new one.
    assert (await get(Invitation, sent["id"])).expires_at <= datetime.now(UTC)
    a = await sign_in(client, "ana")
    r = await client.post(f"{url}/new-link", headers=a)
    assert r.status_code == 200, r.text
    assert (await accept(client, b, r.json()["token"])).status_code == 200
    c = await register(client, "cleo@example.com")
    assert (await accept(client, c, other["token"])).status_code == 200


# ---------------------------------------------------------------------------
# Files, places and calendars
# ---------------------------------------------------------------------------


async def test_pictures_lose_their_files_too(client, s3_client, photos_bucket, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    for _ in range(2):
        r = await client.put(
            "/v1/auth/me/avatar",
            content=jpeg_with_exif(),
            headers={**a, "Content-Type": "image/jpeg"},
        )
        assert r.status_code == 200, r.text
    async with session() as db:
        kept, worn = (await db.scalars(select(UserAvatar).order_by(UserAvatar.created_at))).all()
        sender = GuestPhotoSender(
            diary_id=uuid.UUID(did),
            source_kind="party",
            name="G",
            secret_hash="s",  # noqa: S106
        )
        db.add(sender)
        await db.flush()
        guest = GuestPhoto(
            diary_id=sender.diary_id, sender_id=sender.id, status="ready", dek_ciphertext=b"d"
        )
        db.add(guest)
        await db.flush()
        guest.s3_key = f"guest/{did}/{guest.id}_full.enc"
        s3_client.put_object(Bucket=photos_bucket, Key=guest.s3_key, Body=b"x")
        await db.commit()
    backup.night()
    # The one she wears goes back to her initial; the other one, and the guest's, are deleted.
    assert (await client.delete("/v1/auth/me/avatar", headers=a)).status_code == 200
    r = await client.delete(f"/v1/auth/me/avatars/{kept.id}", headers=a)
    assert r.status_code == 200, r.text
    r = await client.delete(f"/v1/guest-photos/{guest.id}", headers=a)
    assert r.status_code == 204, r.text

    await backup.save_list()
    backup.load()
    assert {kept.s3_key, guest.s3_key} <= backup.keys()
    await backup.apply()
    with (
        patch("app.services.photos.delete_object", side_effect=RuntimeError),
        patch("app.services.guest_photos.delete_object", side_effect=RuntimeError),
    ):
        left = await replay.finish()
    assert {k: v for k, v in left.items() if v} == {
        "guest_photo": {guest.id},
        "profile_picture": {kept.id},
    }
    a = await sign_in(client, "ana")  # hidden all the same
    assert (await client.get("/v1/auth/me/avatar", headers=a)).status_code == 404
    assert not any((await replay.finish()).values())

    assert await get(UserAvatar, kept.id) is None and await get(GuestPhoto, guest.id) is None
    assert backup.keys() == {worn.s3_key}
    r = await client.get(f"/v1/auth/me/avatars/{worn.id}", headers=a)  # hers to choose again
    assert r.status_code == 200


async def test_a_place_from_a_photo_that_was_taken_off(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    pid = await upload_photo(client, a, jpeg_with_exif())
    eid = await _entry_with_photo(client, a, did, pid)
    async with session() as db:
        await db.execute(
            update(Entry).values(location_source="photo", lat=1, lon=2, location_name="SF")
        )
        await db.commit()
    backup.night()
    r = await client.delete(f"/v1/entries/{eid}/photos/{pid}", headers=a)
    assert r.status_code in (200, 204), r.text
    await backup.save_list()
    backup.load()
    await backup.apply()
    with patch("app.workers.tasks.queue_location_refresh") as refresh:
        assert not any((await replay.finish()).values())
    refresh.assert_called_once_with(uuid.UUID(eid))


async def test_a_main_calendar_turned_off_on_a_diary_that_had_not_chosen(
    client,
    backup,  # noqa: F811
):
    """Without a row a diary reads the main calendar, so turning it off is a row of its own."""
    from app.services.calendar_choice import is_turned_off

    a = await person(client, "ana")
    did = uuid.UUID(await _new_diary(client, a))
    backup.night()
    async with session() as db:
        row = DiaryCalendarFilter(diary_id=did, google_calendar_id="primary")
        db.add(row)
        await db.flush()
        row.enabled = False
        db.add(DiaryCalendarFilter(diary_id=did, google_calendar_id="family"))
        await db.commit()

    await backup.restore()

    async with session() as db:
        rows = await db.execute(
            select(DiaryCalendarFilter.google_calendar_id, DiaryCalendarFilter.enabled)
        )
        assert rows.all() == [("primary", False)]
        assert await is_turned_off(db, did, "primary")


# ---------------------------------------------------------------------------
# Keep, late, and nights and lists from before
# ---------------------------------------------------------------------------


async def test_keep_a_kind_now_and_next_time(client, backup):  # noqa: F811
    """Every comment was deleted by a bug, say."""
    a = await person(client, "ana")
    eid = await _entry(client, a, await _new_diary(client, a))
    async with session() as db:
        ana = await user_id("ana@example.com")
        db.add(EntryComment(entry_id=uuid.UUID(eid), user_id=ana, body="Stays"))
        db.add(EntryReaction(entry_id=uuid.UUID(eid), user_id=ana, kind="like"))
        await db.commit()
    backup.night()
    async with session() as db:
        await db.execute(delete(EntryComment))
        await db.execute(delete(EntryReaction))
        await db.commit()

    async def left():
        async with session() as db:
            return [
                await db.scalar(select(func.count()).select_from(m))
                for m in (EntryComment, EntryReaction)
            ]

    await backup.restore(keep=["comment"])
    assert await left() == [1, 0]
    await backup.restore()
    assert await left() == [1, 0]


async def test_a_kept_diary_goes_on_being_scanned(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    backup.night()
    await client.delete(f"/v1/diaries/{did}", headers=a)
    await backup.restore(keep=[uuid.UUID(did)])
    diary = await get(Diary, did)
    assert diary.deleted_at is None and diary.scan_enabled


async def test_the_list_put_over_later_leaves_what_changed_since(
    client,
    backup,  # noqa: F811
):
    for name in ("ana", "ben"):
        await person(client, name)
    backup.night()
    for name in ("ana", "ben"):
        await new_password(client, name)
    await backup.save_list()
    backup.load()
    await backup.apply(without_list=True)
    await new_password(client, "ana", "A-third-password-7")  # since the restore
    await backup.save_list()

    plan = await backup.apply(after_restore=False)

    assert plan.small.changed_since == {("password", await user_id("ana@example.com"))}
    assert await login(client, "ana", "A-third-password-7") == 200
    assert await login(client, "ben", OLD_PASSWORD) == 401


async def test_a_list_from_before_small_things_were_recorded(client, backup):  # noqa: F811
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    backup.night()
    await client.delete(f"/v1/diaries/{did}", headers=a)
    with patch.object(taken_back, "read_table", return_value=[]):
        await backup.save_list()
    backup.load()
    plan = await backup.apply()
    assert plan.small.missing == [] and ("diary", uuid.UUID(did)) in plan.states
    assert await login(client, "ana", OLD_PASSWORD) == 200


async def test_a_night_from_before_small_things_were_recorded(client, backup):  # noqa: F811
    """Migration 0073 runs on the restored night and starts a table of its own, with what is
    off that night. The files win, and their numbers go on."""
    a = await person(client, "ana")
    did, other = [uuid.UUID(await _new_diary(client, a, n)) for n in ("One", "Two")]
    backup.night()
    for i in (did, other):
        await client.patch(f"/v1/diaries/{i}", json={"scan_enabled": False}, headers=a)
    await client.patch(f"/v1/diaries/{other}", json={"scan_enabled": True}, headers=a)
    async with session() as db:
        since = datetime.now(UTC) - timedelta(days=9)
        await taken_back._set_status(db, since, since=since)
        await db.commit()
    await backup.save_list()
    backup.load()
    async with session() as db:  # what 0073 does there
        db.add(TakenBackRecord(subject="scanning", subject_id=other, state="gone", seq=500))
        await taken_back._set_status(db, since, since=datetime.now(UTC))
        await db.commit()

    plan = await backup.apply()

    assert plan.small.night_is_older
    assert await small("scanning") == ["gone", "gone", "back"]
    async with session() as db:
        shown = await replay.preview(db, plan, datetime.now(UTC))
        assert await taken_back.recording_since(db) == since
    assert any("before comments, passwords" in line for line in shown.lines)
    assert not (await get(Diary, did)).scan_enabled and (await get(Diary, other)).scan_enabled


async def test_an_old_list_does_not_bring_pruned_records_back(client, backup):  # noqa: F811
    """Someone reacted, stopped, and reacted again long after: the clean-up has deleted the
    record of the stopping, an old list file still has it."""
    a = await person(client, "ana")
    eid = uuid.UUID(await _entry(client, a, await _new_diary(client, a)))
    ana = await user_id("ana@example.com")
    now = datetime.now(UTC)
    async with session() as db:
        db.add(EntryReaction(entry_id=eid, user_id=ana, kind="like"))
        await db.commit()
        await db.execute(delete(EntryReaction))
        await db.commit()
        await db.execute(update(TakenBackRecord).values(at=now - timedelta(days=200)))
        await db.commit()
    await backup.save_list()
    async with session() as db:
        assert await taken_back.prune(db, now) == 1
        db.add(EntryReaction(entry_id=eid, user_id=ana, kind="love"))
        await db.commit()
    backup.night()

    plan = await backup.restore()

    assert plan.small.missing == []
    async with session() as db:
        assert (await db.scalars(select(EntryReaction.kind))).all() == ["love"]


async def test_a_kind_from_a_later_release_is_kept_and_not_touched(client, backup):  # noqa: F811
    """After a rollback this release may meet records it doesn't know."""
    a = await person(client, "ana")
    eid = uuid.UUID(await _entry(client, a, await _new_diary(client, a)))
    await client.post(f"/v1/entries/{eid}/publish", headers=a)
    backup.night()
    async with session() as db:
        db.add(TakenBackRecord(subject="from_later", subject_id=eid, state="gone"))
        # A state it doesn't know, of a kind it does.
        db.add(TakenBackRecord(subject="entry_hidden", subject_id=eid, state="from_later"))
        await db.commit()
    plan = await backup.restore()
    assert plan.small.states == {}
    assert await small("from_later") == ["gone"]
    assert await small("entry_hidden") == ["from_later"]
    assert (await get(Entry, eid)).status == "published"


async def test_an_error_half_way_leaves_the_old_password(client, backup):  # noqa: F811
    await person(client, "ana")
    backup.night()
    await new_password(client, "ana")
    await backup.save_list()
    backup.load()
    with patch.object(taken_back, "_add_records", side_effect=RuntimeError):
        with pytest.raises(RuntimeError):
            await backup.apply()
    assert await login(client, "ana", OLD_PASSWORD) == 200


async def test_a_removed_friend_stays_removed_when_the_pair_was_made_again(
    client,
    backup,  # noqa: F811
):
    """A night from before migration 0077 gets its friendships from the migration, with other
    ids; a hand-over that is done again makes one too."""
    from app.models import FriendSend, Friendship, WishList
    from app.services import friends

    async with session() as db:
        ana, ben = await make_user(db), await make_user(db)
        one, other = ana.id, ben.id
        await friends.make_friends(db, one, other)
        diary = await make_diary(db, ana)
        page = WishList(diary_id=diary.id, title="Six", list_date=date(2026, 12, 31))
        db.add(page)
        await db.flush()
        db.add(FriendSend(from_user_id=one, to_user_id=other, wish_list_id=page.id))
        await db.commit()
    backup.night()
    async with session() as db:
        await friends.unfriend(db, one, other)
        await db.commit()
    await backup.save_list()

    backup.load()
    async with session() as db:
        await db.execute(update(Friendship).values(id=uuid.uuid4()))
        await db.commit()
    await backup.apply()
    async with session() as db:
        assert not await friends.are_friends(db, one, other)
        assert await db.scalar(select(func.count()).select_from(FriendSend)) == 0
