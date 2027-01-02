"""Row 67: a real dump, what people did after it, a real restore, and the list put over it.

`Backup` does what scripts/nuc/restore.sh does, with pg_dump and psql in the test database's
own container and the photo objects copied aside.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
import structlog
from sqlalchemy import delete, func, insert, select, update
from structlog.testing import capture_logs

from app.admin import status_store
from app.core.auth import deletion_state
from app.core.database import get_session_factory
from app.models import (
    AdminStatus,
    DeletionRecord,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntrySelfShare,
    ErasedHappening,
    Event,
    Invitation,
    OAuthToken,
    Photo,
    PublicLink,
    ReceivedPhoto,
    RefreshToken,
    User,
)
from app.services import deletion_replay as replay
from app.services import erasing, taken_back
from app.services.deletion_records import RECORD_FIELDS, read_snapshots, write_snapshot
from app.workers.hard_delete import hard_delete_lock
from tests.fixtures.factories import make_diary
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.self_share_helpers import make_rule, ready_draft
from tests.integration.sharing_helpers import accept, invite, register, set_name, set_tier
from tests.integration.test_handover import _delete_account, _entry_with_photo, _new_diary

pytestmark = pytest.mark.asyncio

NIGHT = "2026-12-22"


@pytest.fixture(autouse=True)
def quiet(client):
    with (
        patch("app.workers.tasks.generate_entry_draft"),
        patch("app.workers.tasks.queue_location_refresh"),
        patch("app.workers.tasks.refresh_diary_locations"),
    ):
        yield


def session():
    return get_session_factory()()


async def hourly() -> None:
    from app.workers.beat_tasks import _process_hard_deletes

    await _process_hard_deletes()


class Backup:
    def __init__(self, pg, sync_engine, s3, bucket):
        self.pg, self.sync_engine, self.s3, self.bucket = pg, sync_engine, s3, bucket
        self.objects: dict[str, bytes] = {}
        self.files: list[bytes] = []

    def sh(self, cmd: str) -> None:
        res = self.pg.exec(["sh", "-c", cmd])
        assert res.exit_code == 0, res.output.decode()[-2000:]

    def keys(self, prefix: str = "") -> set[str]:
        listed = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
        return {o["Key"] for o in listed.get("Contents", [])}

    def night(self) -> None:
        pg = self.pg
        self.sh(f"pg_dump -U {pg.username} -d {pg.dbname} > /tmp/night.sql")
        self.objects = {
            k: self.s3.get_object(Bucket=self.bucket, Key=k)["Body"].read() for k in self.keys()
        }

    async def save_list(self) -> None:
        """`manage.py deletions export`."""
        async with session() as db:
            records = await replay.read_table(db)
            since = await replay.recording_since(db) or datetime.now(UTC) - timedelta(days=9)
            small = await taken_back.read_table(db)
            small_since = await taken_back.recording_since(db)
        out = io.BytesIO()
        write_snapshot(
            records,
            recording_since=since,
            made_at=datetime.now(UTC),
            out=out,
            taken_back=small,
            taken_back_since=small_since or since,
        )
        self.files.append(out.getvalue())

    def load(self) -> None:
        """The night's database and photos; the list is not applied yet."""
        self.sync_engine.dispose()  # the drop kills its pooled connections
        pg = self.pg
        self.sh(
            f"psql -q -U {pg.username} -d postgres"
            f" -c 'DROP DATABASE \"{pg.dbname}\" WITH (FORCE)' -c 'CREATE DATABASE \"{pg.dbname}\"'"
        )
        self.sh(
            f"psql -q -o /dev/null -v ON_ERROR_STOP=1 -U {pg.username} -d {pg.dbname}"
            " < /tmp/night.sql"
        )
        for key, body in self.objects.items():
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=body)

    async def plan(self, *, keep=(), after_restore=True) -> replay.Plan:
        files, bad = read_snapshots(io.BytesIO(b"".join(b"\n#file x\n" + f for f in self.files)))
        assert bad == {}
        async with session() as db:
            return await replay.make_plan(db, files, keep=keep, after_restore=after_restore)

    async def apply(self, *, keep=(), after_restore=True, without_list=False) -> replay.Plan:
        plan = (
            replay.Plan(after_restore=True, with_list=False)
            if without_list
            else await self.plan(keep=keep, after_restore=after_restore)
        )
        async with hard_delete_lock(wait=True), session() as db:
            night = NIGHT if after_restore else None
            await replay.apply(db, plan, night=night, now=datetime.now(UTC))
            await db.commit()
        return plan

    async def restore(self, *, keep=()) -> replay.Plan:
        """The whole of restore.sh, with the list from just before it."""
        await self.save_list()
        self.load()
        plan = await self.apply(keep=keep)
        left = await replay.finish()
        assert not any(left.values()), left
        return plan


@pytest.fixture
def backup(client, postgres_container, sync_engine, s3_client, photos_bucket):
    """Starts and ends with an empty bucket: finish() may only find this test's photos."""
    b = Backup(postgres_container, sync_engine, s3_client, photos_bucket)
    for key in b.keys():
        s3_client.delete_object(Bucket=photos_bucket, Key=key)
    yield b
    sync_engine.dispose()


async def get(model, i):
    async with session() as db:
        return await db.get(model, uuid.UUID(str(i)))


async def user_id(email: str) -> uuid.UUID:
    async with session() as db:
        return (await db.execute(select(User.id).where(User.email == email))).scalar_one()


async def emails() -> list[str]:
    async with session() as db:
        return sorted((await db.scalars(select(User.email))).all())


async def person(client, name: str, tier: str = "family") -> dict:
    email = f"{name}@example.com"
    headers = await register(client, email)
    await set_tier(email, tier)
    await set_name(email, name.title())
    return headers


async def sign_in(client, name: str) -> dict:
    r = await client.post(
        "/v1/auth/login", json={"email": f"{name}@example.com", "password": "Password1!"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def due(model, *where, days: int = 1) -> None:
    """The deadline passed *days* ago."""
    async with session() as db:
        past = datetime.now(UTC) - timedelta(days=days)
        await db.execute(update(model).where(*where).values(hard_delete_after=past))
        await db.commit()


async def weeks_later() -> None:
    """Every deadline there is passes, and both deleting jobs run."""
    from app.workers.erase import erase_deleted

    await due(User, User.hard_delete_after.is_not(None))
    await due(Diary, Diary.hard_delete_after.is_not(None))
    async with session() as db:
        await db.execute(delete(AdminStatus).where(AdminStatus.key == erasing.SINCE_KEY))
        long_ago = (datetime.now(UTC) - timedelta(days=100)).isoformat()
        db.add(AdminStatus(key=erasing.SINCE_KEY, value={"since": long_ago}))
        await db.commit()
    await hourly()
    await erase_deleted(now=datetime.now(UTC) + timedelta(days=40))


# ---------------------------------------------------------------------------
# These four fail without the list
# ---------------------------------------------------------------------------


async def test_a_cancelled_deletion_survives_a_restore(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    await _delete_account(client, h)
    backup.night()  # that night: waiting to be deleted
    again = await sign_in(client, "ana")
    assert (await client.post("/v1/auth/account/restore", headers=again)).status_code == 204

    await backup.restore()
    await weeks_later()

    assert deletion_state(await get(User, await user_id("ana@example.com"))) == "active"
    assert (await get(Diary, did)).deleted_at is None


async def test_a_diary_given_to_a_later_member_survives_a_restore(client, backup):
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    pid = await upload_photo(client, a, jpeg_with_exif())
    await _entry_with_photo(client, a, did, pid)
    b = await person(client, "ben")
    ana, ben = await user_id("ana@example.com"), await user_id("ben@example.com")
    backup.night()  # that night: Ben has nothing to do with the diary
    sent = await invite(client, a, did, "ben@example.com")
    assert (await accept(client, b, sent["token"])).status_code == 200
    await _delete_account(client, a, {did: ben})
    await due(User, User.id == ana)
    await hourly()

    await backup.restore()
    await weeks_later()

    assert await emails() == ["ben@example.com"]
    assert (await get(Diary, did)).owner_user_id == ben
    assert (await get(Photo, pid)).user_id == ben
    assert backup.keys(f"{ana}/") == set()
    b = await sign_in(client, "ben")
    r = await client.get(f"/v1/photos/{pid}", params={"kind": "original"}, headers=b)
    assert r.status_code == 200


async def test_an_entry_taken_out_of_the_trash_survives_a_restore(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    eid = await _entry(client, h, did)
    await client.delete(f"/v1/entries/{eid}", headers=h)
    backup.night()
    assert (await client.post(f"/v1/entries/{eid}/restore", headers=h)).status_code == 200

    await backup.restore()
    await weeks_later()

    assert (await get(Entry, eid)).deleted_at is None


async def test_a_restored_photo_stays_restored(client, backup):
    """Deleted before that night, and put back after it (row 156)."""
    h = await person(client, "ana")
    pid = await upload_photo(client, h, jpeg_with_exif())
    did = await _new_diary(client, h)
    await _entry_with_photo(client, h, did, pid)
    assert (await client.delete(f"/v1/photos/{pid}", headers=h)).status_code == 204
    backup.night()
    r = await client.post("/v1/photos/restore", json={"photo_ids": [pid]}, headers=h)
    assert r.json()["restored"] == 1, r.text

    await backup.restore()
    await weeks_later()

    assert (await get(Photo, pid)).deleted_at is None
    r = await client.get(f"/v1/photos/{pid}", params={"kind": "original"}, headers=h)
    assert r.status_code == 200


async def test_an_erased_photo_is_erased_again(client, backup):
    h = await person(client, "ana")
    gone, stays = [
        await upload_photo(client, h, jpeg_with_exif(taken=f"2025:08:1{n} 10:00:00"))
        for n in (1, 2)
    ]
    did = await _new_diary(client, h)
    await _entry_with_photo(client, h, did, gone)
    async with session() as db:  # that night: the diary's cover, too
        await db.execute(update(Diary).values(cover_photo_id=uuid.UUID(gone)))
        await db.commit()
    backup.night()
    assert (await client.delete(f"/v1/photos/{gone}", headers=h)).status_code == 204
    async with session() as db:
        await db.execute(update(Diary).values(cover_photo_id=None))
        await db.commit()
    await weeks_later()
    assert await get(Photo, gone) is None

    await backup.restore()  # erased at once, not in another 30 days

    assert await get(Photo, gone) is None and await get(Photo, stays) is not None
    owner = await user_id("ana@example.com")
    assert not [k for k in backup.keys(f"{owner}/") if gone in k]
    assert [k for k in backup.keys(f"{owner}/") if stays in k]


async def _entry(client, headers, did: str) -> str:
    r = await client.post(
        f"/v1/diaries/{did}/entries",
        json={"entry_date": date.today().isoformat(), "title": "Park", "body_markdown": "Swings."},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# The other cases of the design
# ---------------------------------------------------------------------------


async def test_an_erased_account_is_erased_again_before_anyone_can_use_it(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    await _entry_with_photo(client, h, did, await upload_photo(client, h, jpeg_with_exif()))
    ana = await user_id("ana@example.com")
    backup.night()
    await _delete_account(client, h)
    await due(User, User.id == ana)
    await hourly()
    await backup.save_list()

    backup.load()
    assert await emails() == ["ana@example.com"]  # the problem
    await backup.apply()
    assert deletion_state(await get(User, ana)) == "blocked"
    assert not any((await replay.finish()).values())

    assert await emails() == [] and await get(Diary, did) is None and backup.keys() == set()


async def test_waiting_accounts_wait_again_at_least_two_days(client, backup):
    h = await person(client, "ana")
    await person(client, "ben")
    ana, ben = await user_id("ana@example.com"), await user_id("ben@example.com")
    async with session() as db:
        db.add(
            OAuthToken(
                user_id=ana, provider="google", access_token_ciphertext=b"x", scopes_granted=[]
            )
        )
        await db.commit()
    backup.night()
    async with session() as db:  # deleting the account would ask Google to end it
        await db.execute(delete(OAuthToken))
        await db.commit()
    await _delete_account(client, h)
    asked = (await get(User, ana)).hard_delete_after
    async with session() as db:  # asked six and a half days ago
        soon = datetime.now(UTC) + timedelta(hours=12)
        await db.execute(
            update(User).where(User.id == ben).values(deleted_at=soon, hard_delete_after=soon)
        )
        await db.commit()

    await backup.restore()

    assert (await get(User, ana)).hard_delete_after == asked
    left = (await get(User, ben)).hard_delete_after - datetime.now(UTC)
    assert timedelta(hours=47) < left < timedelta(hours=49)
    async with session() as db:
        assert await db.scalar(select(func.count()).select_from(OAuthToken)) == 0
    await hourly()
    assert len(await emails()) == 2
    # Still theirs to take back.
    again = await sign_in(client, "ana")
    assert (await client.post("/v1/auth/account/restore", headers=again)).status_code == 204


async def test_an_account_deleted_in_the_panel(client, backup, sync_engine):
    """Row 142: its owner can't undo it, before or after a restore, and it is erased."""
    from sqlalchemy.orm import Session

    from app.services import account_restore, admin_ops

    await person(client, "ana")
    await person(client, "ben")
    ana, ben = await user_id("ana@example.com"), await user_id("ben@example.com")
    async with session() as db:  # deleted in the panel before there were dates
        await db.execute(update(User).where(User.id == ben).values(deleted_at=datetime.now(UTC)))
        await db.commit()
    backup.night()
    with Session(sync_engine) as db:
        admin_ops.soft_delete_user(db, db.get(User, ana), datetime.now(UTC))
        db.commit()
    asked = (await get(User, ana)).hard_delete_after

    async def shut() -> None:
        assert deletion_state(await get(User, ana)) == "blocked"
        r = await client.post(
            "/v1/auth/login", json={"email": "ana@example.com", "password": "Password1!"}
        )
        assert r.status_code in (401, 403)
        async with session() as db:  # no last-chance email with a link either
            late = asked - timedelta(hours=1)
            assert await account_restore.queue_last_chance(db, ana, late) is False

    await shut()
    await backup.restore()
    assert (await get(User, ana)).hard_delete_after == asked
    await shut()

    await hourly()  # not yet
    assert await emails() == ["ana@example.com", "ben@example.com"]
    await weeks_later()
    assert await emails() == ["ben@example.com"]
    assert (await get(User, ben)).hard_delete_after is None


async def test_an_overdue_account_the_list_does_not_mention_gets_two_days(client, backup):
    """Waiting that night, and the outage outlasted its week: they may have meant to keep it."""
    h = await person(client, "ana")
    await _delete_account(client, h)
    await due(User, User.email == "ana@example.com", days=3)
    backup.night()
    await backup.restore()
    await hourly()
    assert await emails() == ["ana@example.com"]


async def test_diaries_to_the_trash_and_back(client, backup):
    h = await person(client, "ana")
    to_trash, back, erased = [await _new_diary(client, h, n) for n in ("One", "Two", "Three")]
    await client.delete(f"/v1/diaries/{back}", headers=h)
    backup.night()
    assert (await client.delete(f"/v1/diaries/{to_trash}", headers=h)).status_code == 200
    assert (await client.post(f"/v1/diaries/{back}/restore", headers=h)).status_code == 200
    await client.delete(f"/v1/diaries/{erased}", headers=h)
    await due(Diary, Diary.id == uuid.UUID(erased))
    await hourly()

    await backup.restore()

    trashed, active = await get(Diary, to_trash), await get(Diary, back)
    assert trashed.deleted_at and trashed.hard_delete_after and not trashed.scan_enabled
    assert (active.deleted_at, active.hard_delete_after) == (None, None) and active.scan_enabled
    assert await get(Diary, erased) is None


async def test_entries_erased_again_even_in_a_trashed_diary_and_never_drafted_anew(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    trashed, erased = await _entry(client, h, did), await _entry(client, h, did)
    async with session() as db:
        db.add(
            Event(
                diary_id=uuid.UUID(did),
                entry_id=uuid.UUID(erased),
                source="google_calendar",
                external_id="e1",
                payload={"summary": "Swimming"},
                occurred_at=datetime.now(UTC),
            )
        )
        await db.commit()
    backup.night()
    await client.delete(f"/v1/entries/{erased}", headers=h)
    await weeks_later()
    await client.delete(f"/v1/entries/{trashed}", headers=h)
    when = (await get(Entry, trashed)).deleted_at
    await client.delete(f"/v1/diaries/{did}", headers=h)

    await backup.restore()

    assert await get(Entry, erased) is None
    assert (await get(Entry, trashed)).deleted_at == when
    async with session() as db:  # so the next scan doesn't write it again
        assert await db.scalar(select(func.count()).select_from(ErasedHappening)) > 0


async def test_a_declined_hand_over_stays_declined(client, backup):
    a, b = await person(client, "ana"), await person(client, "ben")
    did = await _new_diary(client, a)
    ben = await user_id("ben@example.com")
    sent = await invite(client, a, did, "ben@example.com")
    await accept(client, b, sent["token"])
    await _delete_account(client, a, {did: ben})
    backup.night()
    r = await client.post(f"/v1/diaries/{did}/handover/decline", headers=b)
    assert r.status_code == 204

    await backup.restore()
    assert (await get(Diary, did)).handover_to_user_id is None
    await weeks_later()
    assert await get(Diary, did) is None and await emails() == ["ben@example.com"]


async def test_a_waiting_hand_over_reaches_someone_who_joined_later(client, backup):
    a, b = await person(client, "ana"), await person(client, "ben")
    did = await _new_diary(client, a)
    ben = await user_id("ben@example.com")
    backup.night()
    sent = await invite(client, a, did, "ben@example.com")
    await accept(client, b, sent["token"])
    await _delete_account(client, a, {did: ben})

    await backup.restore()
    await weeks_later()
    assert (await get(Diary, did)).owner_user_id == ben


async def test_a_diary_passed_on_twice_goes_to_the_last(client, backup):
    a, b, c = [await person(client, n) for n in ("ana", "ben", "cleo")]
    did = await _new_diary(client, a)
    pid = await upload_photo(client, a, jpeg_with_exif())
    await _entry_with_photo(client, a, did, pid)
    backup.night()
    for giver, taker, name in ((a, b, "ben"), (b, c, "cleo")):
        sent = await invite(client, giver, did, f"{name}@example.com")
        assert (await accept(client, taker, sent["token"])).status_code == 200
        await _delete_account(client, giver, {did: await user_id(f"{name}@example.com")})
        await due(User, User.hard_delete_after.is_not(None))
        await hourly()
    assert await emails() == ["cleo@example.com"]
    cleo = await user_id("cleo@example.com")

    await backup.restore()

    assert await emails() == ["cleo@example.com"]
    assert (await get(Diary, did)).owner_user_id == cleo
    c = await sign_in(client, "cleo")
    r = await client.get(f"/v1/photos/{pid}", params={"kind": "original"}, headers=c)
    assert r.status_code == 200
    assert all(k.startswith(f"{cleo}/") for k in backup.keys())


async def test_a_diary_whose_new_owner_is_not_here_is_held_then_given(client, backup):
    a = await person(client, "ana")
    did, other = await _new_diary(client, a), await _new_diary(client, a, "Other")
    ana = await user_id("ana@example.com")
    backup.night()
    b = await person(client, "ben")  # signed up after that night
    sent = await invite(client, a, did, "ben@example.com")
    await accept(client, b, sent["token"])
    await _delete_account(client, a, {did: await user_id("ben@example.com")})
    await due(User, User.id == ana)
    await hourly()
    assert await emails() == ["ben@example.com"]

    await backup.restore()
    await weeks_later()  # nothing takes them while they are held

    assert (await get(Diary, did)).deleted_at is not None
    assert deletion_state(await get(User, ana)) == "blocked"
    assert await get(Diary, other) is None  # erased, as it was
    async with session() as db:
        assert [i["diary"] for i in await replay.held_diaries(db)] == [did]

    # A second restore of the same night holds them again.
    backup.files.clear()
    await backup.restore()
    assert deletion_state(await get(User, ana)) == "blocked"

    now = datetime.now(UTC)
    async with session() as db:
        with pytest.raises(replay.ReplayError):
            await replay.give(db, uuid.UUID(did), "ben@example.com", now)
    await person(client, "ben")
    async with session() as db:
        await replay.give(db, uuid.UUID(did), "ben@example.com", now)
        await db.commit()
    await hourly()
    assert await emails() == ["ben@example.com"]
    diary = await get(Diary, did)
    assert diary.owner_user_id == await user_id("ben@example.com") and diary.deleted_at is None
    async with session() as db:
        assert await replay.held_diaries(db) == []


async def test_a_held_choice_goes_back_to_waiting(client, backup):
    """The owner only chose someone who isn't here; their own deletion is still waiting."""
    a = await person(client, "ana")
    did = await _new_diary(client, a)
    ana = await user_id("ana@example.com")
    backup.night()
    b = await person(client, "ben")
    sent = await invite(client, a, did, "ben@example.com")
    await accept(client, b, sent["token"])
    await _delete_account(client, a, {did: await user_id("ben@example.com")})
    asked = (await get(User, ana)).hard_delete_after

    await backup.restore()
    assert deletion_state(await get(User, ana)) == "blocked"

    await person(client, "ben")
    ben = await user_id("ben@example.com")
    async with session() as db:
        await replay.give(db, uuid.UUID(did), "ben@example.com", datetime.now(UTC))
        await db.commit()
    assert (await get(User, ana)).hard_delete_after == asked
    diary = await get(Diary, did)
    assert (diary.owner_user_id, diary.handover_to_user_id) == (ana, ben)
    await weeks_later()
    assert (await get(Diary, did)).owner_user_id == ben


async def test_people_links_and_invitations_that_were_ended(client, backup):
    a, b, c = [await person(client, n) for n in ("ana", "ben", "cleo")]
    did = await _new_diary(client, a)
    sent = await invite(client, a, did, "ben@example.com")
    await accept(client, b, sent["token"])
    waiting = await invite(client, a, did, "cleo@example.com")
    stays = await invite(client, a, did, "dora@example.com")
    async with session() as db:
        link = PublicLink(
            diary_id=uuid.UUID(did),
            kind="party",
            target_id=uuid.uuid4(),
            token_hash="h",  # noqa: S106
            token_encrypted=b"e",
        )
        db.add(link)
        await db.commit()
        link_id = link.id
    backup.night()  # that night: Ben is in, Cleo is invited, the link works
    assert (await accept(client, c, waiting["token"])).status_code == 200
    for name in ("ben", "cleo"):
        i = await user_id(f"{name}@example.com")
        r = await client.delete(f"/v1/diaries/{did}/permissions/{i}", headers=a)
        assert r.status_code == 204
    async with session() as db:
        await db.execute(update(PublicLink).values(revoked_at=datetime.now(UTC)))
        await db.commit()

    plan = await backup.restore()

    async with session() as db:
        assert await db.scalar(select(func.count()).select_from(DiaryPermission)) == 0
        assert (await db.scalars(select(Invitation.id))).all() == [uuid.UUID(stays["id"])]
    assert (await get(PublicLink, link_id)).revoked_at is not None
    # Cleo's invitation was still open that night: it must not let her in again.
    c = await sign_in(client, "cleo")
    assert (await accept(client, c, waiting["token"])).status_code == 404
    assert plan.gone("member") and plan.gone("link")


async def test_a_deleted_photo_also_leaves_the_box_it_came_in(client, backup):
    h = await person(client, "ana")
    pid = await upload_photo(client, h, jpeg_with_exif())
    async with session() as db:
        db.add(
            ReceivedPhoto(
                user_id=await user_id("ana@example.com"),
                photo_id=uuid.UUID(pid),
                from_name="B",
                status="ready",
            )
        )
        await db.commit()
    backup.night()
    assert (await client.delete(f"/v1/photos/{pid}", headers=h)).status_code == 204
    await backup.restore()
    async with session() as db:
        assert await db.scalar(select(func.count()).select_from(ReceivedPhoto)) == 0
    assert await get(Photo, pid) is None and backup.keys() == set()


async def test_everyone_is_signed_out_and_can_sign_in(client, backup):
    await person(client, "ana")
    backup.night()
    await backup.restore()
    async with session() as db:
        alive = select(func.count()).where(RefreshToken.revoked_at.is_(None))
        assert await db.scalar(alive) == 0
    h = await sign_in(client, "ana")
    assert (await client.get("/v1/auth/me", headers=h)).status_code == 200


@pytest.mark.parametrize("without_list", [False, True])
async def test_drafts_that_would_share_themselves_ask_instead(client, backup, without_list):
    """Row 169: "Keep as draft" pressed since that night is lost with it."""
    await person(client, "ana")
    async with session() as db:
        ana = await db.scalar(select(User))
        diary = await make_diary(db, ana)
        await ready_draft(db, diary, await make_rule(db, diary), ana)
    backup.night()
    if without_list:
        backup.load()
        await backup.apply(without_list=True)
    else:
        await backup.restore()
    async with session() as db:
        kept = (await db.scalars(select(EntrySelfShare))).one()
        assert (kept.stopped_at is not None, kept.stopped_by_user_id) == (True, None)


# ---------------------------------------------------------------------------
# How it is done
# ---------------------------------------------------------------------------


async def test_the_counter_goes_on_and_a_second_restore_repeats_it(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    backup.night()
    await client.delete(f"/v1/diaries/{did}", headers=h)
    await backup.restore()

    async with session() as db:
        top = await db.scalar(select(func.max(DeletionRecord.seq)))
    h = await sign_in(client, "ana")
    assert (await client.post(f"/v1/diaries/{did}/restore", headers=h)).status_code == 200
    async with session() as db:
        assert await db.scalar(select(func.max(DeletionRecord.seq))) > top

    await backup.restore()
    assert (await get(Diary, did)).deleted_at is None


async def test_applying_twice_changes_nothing(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    backup.night()
    await client.delete(f"/v1/diaries/{did}", headers=h)
    await backup.save_list()
    backup.load()

    async def state():
        async with session() as db:
            rows = await db.execute(select(Diary.deleted_at, Diary.hard_delete_after))
            ids = await db.scalars(select(DeletionRecord.id).order_by(DeletionRecord.seq))
            return rows.all(), ids.all()

    await backup.apply()
    once = await state()
    plan = await backup.apply()
    assert plan.missing == [] and await state() == once


async def test_an_error_half_way_changes_nothing(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    backup.night()
    await _delete_account(client, h)
    await client.delete(f"/v1/diaries/{did}", headers=h)
    await backup.save_list()
    backup.load()
    with patch.object(replay, "_add_records", side_effect=RuntimeError):
        with pytest.raises(RuntimeError):
            await backup.apply()
    assert deletion_state(await get(User, await user_id("ana@example.com"))) == "active"


async def test_keep_leaves_an_account_and_what_is_in_it_now_and_next_time(client, backup):
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    eid = await _entry(client, h, did)
    ana = await user_id("ana@example.com")
    backup.night()
    await due(User, User.id == ana)  # wrongly deleted, by a bug say
    async with session() as db:
        await db.execute(update(User).values(deleted_at=datetime.now(UTC)))
        await db.execute(update(Entry).values(deleted_at=datetime.now(UTC)))
        await db.commit()
    await hourly()
    assert await emails() == []

    plan = await backup.restore(keep=[ana])
    assert ("diary", uuid.UUID(did)) in plan.kept
    await weeks_later()
    assert await emails() == ["ana@example.com"]
    assert (await get(Entry, eid)).deleted_at is None

    await backup.restore()  # the next one remembers
    await weeks_later()
    assert await emails() == ["ana@example.com"] and await get(Entry, eid) is not None


async def test_keep_refuses_an_id_that_is_not_in_the_plan(client, backup):
    await backup.save_list()
    with pytest.raises(replay.ReplayError, match="not in the plan"):
        await backup.plan(keep=[uuid.uuid4()])


async def test_no_list_at_all_is_refused(client, backup):
    with pytest.raises(replay.ReplayError):
        await backup.plan()


async def test_a_night_from_before_the_list_was_kept(client, backup):
    """Migration 0069 runs on the restored night and starts a table of its own, counted from
    1 again. The files win, and their numbers go on."""
    h = await person(client, "ana")
    did, kept = await _new_diary(client, h), await _new_diary(client, h, "Two")
    await client.delete(f"/v1/diaries/{kept}", headers=h)
    async with session() as db:
        await db.execute(delete(DeletionRecord))
        await db.commit()
    backup.night()
    await client.post(f"/v1/diaries/{kept}/restore", headers=h)
    await client.delete(f"/v1/diaries/{did}", headers=h)
    await backup.save_list()
    backup.load()
    async with session() as db:  # what 0069 does there
        own = {"subject": "diary", "gone": False, "deleted_at": datetime.now(UTC)}
        for n in range(5):
            i = uuid.UUID(kept) if n == 4 else uuid.uuid4()
            await db.execute(insert(DeletionRecord).values(**own, subject_id=i, seq=100 + n))
        since = {"since": datetime.now(UTC).isoformat()}
        await status_store.set_status_async(
            db, "deletions_recording_since", since, datetime.now(UTC)
        )
        await db.commit()

    plan = await backup.apply()

    assert plan.night_is_older
    async with session() as db:
        shown = await replay.preview(db, plan, datetime.now(UTC))
        assert any("can't be known" in line for line in shown.lines)
        assert (await db.scalars(select(DeletionRecord.id))).all() == [
            r.id for r in sorted(plan.missing, key=lambda r: r.seq)
        ]
        assert (await replay.recording_since(db)) == plan.recording_since
    assert (await get(Diary, kept)).deleted_at is None
    assert (await get(Diary, did)).deleted_at is not None


async def test_a_restore_without_the_list_then_the_list_turns_up(client, backup):
    h = await person(client, "ana")
    gone, used = await _new_diary(client, h, "Gone"), await _new_diary(client, h, "Used")
    backup.night()
    for did in (gone, used):
        await client.delete(f"/v1/diaries/{did}", headers=h)
        await due(Diary, Diary.id == uuid.UUID(did))
    await hourly()
    await backup.save_list()
    backup.load()
    await backup.apply(without_list=True)
    h = await sign_in(client, "ana")
    # Since then she put one in the trash and took it out again.
    await client.delete(f"/v1/diaries/{used}", headers=h)
    await client.post(f"/v1/diaries/{used}/restore", headers=h)
    await backup.save_list()

    plan = await backup.apply(after_restore=False)

    assert plan.changed_since == {("diary", uuid.UUID(used))}
    assert not any((await replay.finish()).values())
    assert await get(Diary, gone) is None
    assert (await get(Diary, used)).deleted_at is None


async def test_after_a_restore_without_the_list_old_records_do_not_come_back(client, backup):
    """Someone deleted their diary, the server was restored without the list, and they have
    used the diary since. The next restore, months later, must not delete it."""
    h = await person(client, "ana")
    did = await _new_diary(client, h)
    backup.night()
    await client.delete(f"/v1/diaries/{did}", headers=h)
    await backup.save_list()
    backup.load()
    await backup.apply(without_list=True)

    for _ in range(2):
        backup.night()
        plan = await backup.restore()
        assert plan.set_aside == 1
        assert (await get(Diary, did)).deleted_at is None


async def test_the_plan_names_people_on_the_screen_only(client, backup, capfd):
    h = await person(client, "ana")
    await _new_diary(client, h, "Mia's diary")
    ana = await user_id("ana@example.com")
    backup.night()
    await _delete_account(client, h)
    await due(User, User.id == ana)
    await hourly()
    await backup.save_list()
    backup.load()

    structlog.reset_defaults()
    with capture_logs() as logs:
        plan = await backup.plan()
        async with session() as db:
            shown = await replay.preview(db, plan, datetime.now(UTC))
        await backup.apply()
        await replay.finish()

    text_shown = "\n".join(shown.lines)
    assert "Ana, ana@example.com (1 diaries, 0 photos)" in text_shown and str(ana) in text_shown
    assert "Mia's diary" in text_shown
    assert shown.counts == {"delete account": 1, "delete diary": 1}
    for secret in ("ana@", "Mia"):
        assert secret not in str(logs) and secret not in str(shown.counts)


async def test_the_rehearsal(client, backup):
    now = datetime.now(UTC)
    async with session() as db:
        assert await replay.rehearse(db, now) == []  # an empty copy: nothing to try
        await db.rollback()
    h = await person(client, "ana")
    await person(client, "ben")
    did = await _new_diary(client, h)
    pid = await upload_photo(client, h, jpeg_with_exif())
    async with session() as db:
        eid, ben = uuid.UUID(await _entry(client, h, did)), await user_id("ben@example.com")
        db.add(EntryComment(entry_id=eid, user_id=ben, body="Lovely"))
        await db.commit()
    assert (await client.post(f"/v1/entries/{eid}/publish", headers=h)).status_code == 200
    c = await person(client, "cleo")
    sent = await invite(client, h, did, "cleo@example.com", "editor")
    assert (await accept(client, c, sent["token"])).status_code == 200
    async with session() as db:
        assert await replay.rehearse(db, now) == []
        await db.rollback()
    with (
        patch.object(replay, "_accounts"),
        patch.object(replay, "_photos"),
        patch.object(taken_back, "apply"),
    ):
        async with session() as db:
            assert len(await replay.rehearse(db, now)) == 6
            await db.rollback()
    # Nothing of it stays.
    assert deletion_state(await get(User, await user_id("ana@example.com"))) == "active"
    assert (await get(Photo, pid)).deleted_at is None
    assert (await get(Diary, did)).owner_user_id == await user_id("ana@example.com")
    async with session() as db:
        assert await db.scalar(select(func.count()).select_from(DeletionRecord)) == 0
        assert await db.scalar(select(func.count()).select_from(EntryComment)) == 1


async def test_the_table_and_the_file_have_the_same_columns():
    assert set(RECORD_FIELDS) == {c.name for c in DeletionRecord.__table__.columns}
