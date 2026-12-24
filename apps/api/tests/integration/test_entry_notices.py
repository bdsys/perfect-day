"""Phone notices: who is told of a new entry, when, and when a phone is forgotten."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, select, update
from structlog.testing import capture_logs

from app.core.config import get_settings
from app.core.security import create_access_token
from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    NotificationPreferences,
    PushSubscription,
    RefreshToken,
    User,
)
from app.services import web_push
from app.services.web_push import _b64, _point
from tests.fixtures.factories import make_diary, make_entry, make_user

# Noon in Los Angeles.
NOW = datetime(2026, 12, 22, 20, 0, tzinfo=UTC)
LA = "America/Los_Angeles"
AUTH = b"a" * 16


class Relay:
    """The browser makers' push services, and what each phone could read."""

    def __init__(self) -> None:
        self.keys: dict[str, ec.EllipticCurvePrivateKey] = {}
        self.got: list[tuple[str, str]] = []
        self.answers: dict[str, int] = {}
        self.asked = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        url = str(request.url)
        status = self.answers.get(url, 201)
        if status == 201:
            plain = http_ece.decrypt(
                request.content, private_key=self.keys[url], auth_secret=AUTH, version="aes128gcm"
            )
            self.got.append((url.rsplit("/", 1)[1], plain.decode().strip()))
        return httpx.Response(status)

    @property
    def titles(self) -> list[str]:
        return [text.removeprefix('{"title": "').removesuffix('"}') for _, text in self.got]


@pytest.fixture
def relay(monkeypatch, db_session):
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "11" * 32)
    get_settings.cache_clear()
    fake = Relay()
    real = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs.pop("trust_env") is False
        return real(transport=httpx.MockTransport(fake), **kwargs)

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("httpx.AsyncClient", client)
    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    return fake


async def run(now: datetime = NOW) -> None:
    from app.workers.push_tasks import _send_entry_notices

    await _send_entry_notices(now)


async def _person(db, name=None, zone=LA) -> User:
    user = await make_user(db, display_name=name)
    if zone:
        db.add(NotificationPreferences(user_id=user.id, timezone=zone))
        await db.commit()
    return user


async def _phone(db, relay, user, name="phone", at=NOW - timedelta(days=30)) -> PushSubscription:
    family = uuid.uuid4()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=uuid.uuid4().hex,
            family_id=family,
            expires_at=NOW + timedelta(days=30),
        )
    )
    key = ec.generate_private_key(ec.SECP256R1())
    endpoint = f"https://fcm.googleapis.com/fcm/send/{name}"
    relay.keys[endpoint] = key
    row = PushSubscription(
        user_id=user.id,
        session_family_id=family,
        endpoint=endpoint,
        p256dh=_b64(_point(key.public_key())),
        auth=_b64(AUTH),
        created_at=at,
    )
    db.add(row)
    await db.commit()
    return row


async def _share(db, diary, user, role="viewer") -> DiaryPermission:
    row = DiaryPermission(diary_id=diary.id, user_id=user.id, role=role)
    db.add(row)
    await db.commit()
    return row


async def _publish(db, diary, at: datetime, **fields) -> Entry:
    entry = await make_entry(db, diary, title="Emma at the pool", status="published")
    entry.published_at = at
    for key, value in fields.items():
        setattr(entry, key, value)
    await db.commit()
    return entry


@pytest.fixture
async def family(db_session, relay):
    """Dad keeps a diary; Grandma follows it, with notices on her phone."""
    dad = await _person(db_session, "Dad")
    grandma = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, dad, name="Emma")
    permission = await _share(db_session, diary, grandma)
    phone = await _phone(db_session, relay, grandma)
    return dad, grandma, diary, permission, phone


async def _phones(db) -> list[str]:
    rows = await db.scalars(select(PushSubscription.endpoint))
    return sorted(e.rsplit("/", 1)[1] for e in rows.all())


AGO = timedelta(minutes=11)


async def test_family_hear_of_a_new_entry_once_and_only_who_it_is_from(db_session, relay, family):
    dad, _, diary, _, _ = family
    await _phone(db_session, relay, dad, "dads")  # the keeper never hears of their own
    await _publish(db_session, diary, NOW - AGO, published_by_user_id=dad.id)
    with capture_logs() as logs:
        await run()
        await run(NOW + timedelta(minutes=2))
        await run(NOW + timedelta(hours=5))
    assert relay.got == [("phone", '{"title": "A new entry from Dad"}')]
    assert "googleapis" not in str(logs) and "Dad" not in str(logs)


async def test_a_sitting_is_one_notice(db_session, relay, family):
    _, _, diary, _, _ = family
    for minutes in (18, 14, 9):
        await _publish(db_session, diary, NOW - timedelta(minutes=minutes))
    await run()
    assert relay.titles == []  # still at it: the last was 9 minutes ago
    await run(NOW + timedelta(minutes=2))
    assert relay.titles == ["New entries from Dad"]


async def test_a_long_sitting_is_told_after_half_an_hour(db_session, relay, family):
    _, _, diary, _, _ = family
    for minutes in (31, 22, 13, 4):
        await _publish(db_session, diary, NOW - timedelta(minutes=minutes))
    await run()
    assert relay.titles == ["New entries from Dad"]


async def test_the_next_sitting_waits_three_hours(db_session, relay, family):
    _, _, diary, _, _ = family
    await _publish(db_session, diary, NOW - AGO)
    await run()
    await _publish(db_session, diary, NOW + timedelta(minutes=30))
    await run(NOW + timedelta(hours=2, minutes=58))
    assert len(relay.got) == 1
    await run(NOW + timedelta(hours=3))
    assert relay.titles == ["A new entry from Dad"] * 2


async def test_quiet_at_night_where_the_person_is(db_session, relay, family):
    _, _, diary, _, _ = family
    evening = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)  # 22:00 in Los Angeles
    await _publish(db_session, diary, evening - AGO)
    await run(evening)
    await run(datetime(2026, 12, 23, 14, 58, tzinfo=UTC))  # 06:58
    assert relay.got == []
    await run(datetime(2026, 12, 23, 15, 0, tzinfo=UTC))  # 07:00
    assert relay.titles == ["A new entry from Dad"]


async def test_no_time_zone_saved_uses_the_diarys(db_session, relay):
    dad = await _person(db_session, "Dad")
    aunt = await _person(db_session, "Aunt", zone=None)  # no preferences row at all
    diary = await make_diary(db_session, dad, timezone="Europe/London")
    await _share(db_session, diary, aunt)
    await _phone(db_session, relay, aunt)
    await _publish(db_session, diary, NOW - AGO)
    await run()  # 20:00 in London
    assert relay.got == []


async def test_what_is_never_told(db_session, relay, family):
    dad, grandma, diary, _, _ = family
    await make_entry(db_session, diary)  # a draft
    await _publish(db_session, diary, NOW - AGO, published_by_user_id=grandma.id)
    await _publish(db_session, diary, NOW - AGO, created_by_user_id=grandma.id)
    await _publish(db_session, diary, NOW - AGO, deleted_at=NOW)
    await _publish(db_session, diary, NOW - timedelta(hours=25))
    await make_diary(db_session, grandma, name="Hers")
    stranger = await make_diary(db_session, dad, name="Not shared")
    await _publish(db_session, stranger, NOW - AGO)
    await run()
    assert relay.asked == 0


async def test_opening_the_feed_first_cancels_it(db_session, relay, family):
    _, _, diary, permission, _ = family
    await _publish(db_session, diary, NOW - AGO)
    permission.entries_seen_at = NOW - timedelta(minutes=5)
    await db_session.commit()
    await run()
    assert relay.asked == 0


@pytest.mark.parametrize(
    "how", ["removed", "diary_deleted", "unpublished", "made_private", "muted", "leaving"]
)
async def test_checked_when_it_is_sent(db_session, relay, family, how):
    _, grandma, diary, permission, _ = family
    other = await make_diary(db_session, await _person(db_session, "Aunt"), name="Other")
    await _share(db_session, other, grandma)
    entry = await _publish(db_session, diary, NOW - AGO)
    if how == "removed":
        await db_session.delete(permission)
    elif how == "diary_deleted":
        diary.deleted_at = NOW
    elif how == "unpublished":
        entry.status, entry.published_at = "draft", None
    elif how == "made_private":
        entry.status = "just_us"
    elif how == "muted":
        permission.notifications_muted = True
    else:
        grandma.deleted_at, grandma.hard_delete_after = NOW, NOW + timedelta(days=7)
    await db_session.commit()
    await run()
    assert relay.asked == 0


# --- Just for us ---


@pytest.fixture
async def uma(db_session, relay, family) -> DiaryPermission:
    """Edits the diary, with notices on her phone."""
    dad, _, diary, _, _ = family
    dad.subscription_tier = "family"
    uma = await _person(db_session, "Uma")
    await _phone(db_session, relay, uma, "umas")
    return await _share(db_session, diary, uma, role="editor")


async def _run_for_a_day() -> None:
    for hours in (0, 1, 3, 4, 13, 16, 20, 23):
        await run(NOW + timedelta(hours=hours))


async def test_just_for_us_is_told_to_editors_only_and_not_later_either(
    db_session, relay, family, uma
):
    _, _, diary, permission, _ = family
    await _publish(db_session, diary, NOW - AGO, status="just_us")
    await _run_for_a_day()
    assert relay.got == [("umas", '{"title": "A new entry from Dad"}')]
    await db_session.refresh(permission)
    assert (permission.entries_notified_at, permission.notify_after) == (None, None)


async def test_a_private_entry_changes_neither_the_words_nor_the_time(
    db_session, relay, family, uma
):
    _, _, diary, _, _ = family
    await _publish(db_session, diary, NOW - AGO)
    await _publish(db_session, diary, NOW - timedelta(minutes=5), status="just_us")
    await run()  # for Uma the sitting isn't over
    assert relay.got == [("phone", '{"title": "A new entry from Dad"}')]
    await run(NOW + timedelta(minutes=6))
    assert relay.got[1:] == [("umas", '{"title": "New entries from Dad"}')]


async def test_an_editor_the_plan_does_not_allow_is_not_told(db_session, relay, family, uma):
    dad, _, diary, _, _ = family
    dad.subscription_tier = "plus"
    await _publish(db_session, diary, NOW - AGO, status="just_us")
    await _run_for_a_day()
    assert relay.asked == 0


async def test_shared_with_everyone_it_is_told_once(db_session, relay, family):
    _, _, diary, _, _ = family
    entry = await _publish(db_session, diary, NOW - AGO, status="just_us")
    await run()
    assert relay.asked == 0
    # What PUT /v1/entries/{id}/audience does: news to them, as if published now.
    entry.status, entry.published_at = "published", NOW + timedelta(hours=1)
    await db_session.commit()
    await run(NOW + timedelta(hours=1, minutes=11))
    await run(NOW + timedelta(hours=5))
    assert relay.got == [("phone", '{"title": "A new entry from Dad"}')]


async def test_becoming_an_editor_sends_nothing_for_what_was_private(
    client, db_session, relay, family
):
    dad, grandma, diary, permission, _ = family
    dad.subscription_tier = "family"
    await _publish(db_session, diary, NOW - AGO, status="just_us")
    r = await client.patch(
        f"/v1/diaries/{diary.id}/permissions/{grandma.id}",
        json={"role": "editor"},
        headers={"Authorization": f"Bearer {create_access_token(str(dad.id))}"},
    )
    assert r.status_code == 200, r.text
    await _run_for_a_day()
    assert relay.asked == 0
    # The next one is told as usual. The role was changed at the real time, so go from there.
    await db_session.refresh(permission)
    later = permission.entries_notified_at.replace(hour=20) + timedelta(days=1)
    await _publish(db_session, diary, later - AGO, status="just_us")
    await run(later)
    assert relay.titles == ["A new entry from Dad"]


async def test_only_entries_from_after_the_phone_was_turned_on(db_session, relay, family):
    _, grandma, diary, _, _ = family
    await _publish(db_session, diary, NOW - timedelta(minutes=20))
    await _phone(db_session, relay, grandma, "new", at=NOW - timedelta(minutes=15))
    await run()
    assert [phone for phone, _ in relay.got] == ["phone"]


async def test_one_notice_per_keeper_on_every_phone(db_session, relay, family):
    dad, grandma, diary, _, _ = family
    second = await make_diary(db_session, dad, name="Leo")
    await _share(db_session, second, grandma)
    aunts = await make_diary(db_session, await _person(db_session, None), name="Aunts")
    await _share(db_session, aunts, grandma)
    await _phone(db_session, relay, grandma, "tablet")
    for d in (diary, second, aunts):
        await _publish(db_session, d, NOW - AGO)
    await run()
    assert sorted(relay.got) == [
        (phone, f'{{"title": "{title}"}}')
        for phone in ("phone", "tablet")
        for title in ("A new entry on Perfect Day", "New entries from Dad")
    ]


# ---------------------------------------------------------------------------
# When it doesn't arrive
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [404, 410])
async def test_a_phone_that_is_gone_is_forgotten(db_session, relay, family, status):
    _, _, diary, _, phone = family
    relay.answers[phone.endpoint] = status
    await _publish(db_session, diary, NOW - AGO)
    await run()
    assert await _phones(db_session) == []
    await run(NOW + timedelta(hours=4))
    assert relay.asked == 1


async def test_a_passing_failure_is_tried_again(db_session, relay, family):
    _, _, diary, _, phone = family
    relay.answers[phone.endpoint] = 503
    await _publish(db_session, diary, NOW - AGO)
    with capture_logs() as logs:
        await run()
        await run(NOW + timedelta(minutes=14))
    assert relay.asked == 1
    failed = [line for line in logs if line["event"] == "push_send_failed"]
    assert [(f["relay"], f["code"]) for f in failed] == [("google", "503")]
    assert "googleapis" not in str(logs)
    relay.answers.clear()
    await run(NOW + timedelta(minutes=15))
    assert relay.titles == ["A new entry from Dad"]
    assert await _phones(db_session) == ["phone"]


async def test_a_refusal_is_not_tried_again(db_session, relay, family):
    _, _, diary, _, phone = family
    relay.answers[phone.endpoint] = 403
    await _publish(db_session, diary, NOW - AGO)
    await run()
    await run(NOW + timedelta(hours=1))
    assert relay.asked == 1
    assert await _phones(db_session) == ["phone"]


async def test_one_phone_reached_is_enough(db_session, relay, family):
    _, grandma, diary, _, phone = family
    await _phone(db_session, relay, grandma, "tablet")
    relay.answers[phone.endpoint] = 500
    await _publish(db_session, diary, NOW - AGO)
    await run()
    await run(NOW + timedelta(hours=1))
    assert [phone for phone, _ in relay.got] == ["tablet"]
    assert relay.asked == 2


async def test_without_a_key_nothing_is_sent(db_session, relay, family, monkeypatch):
    _, _, diary, _, _ = family
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "")
    get_settings.cache_clear()
    assert web_push.public_key() is None
    await _publish(db_session, diary, NOW - AGO)
    await run()
    assert relay.asked == 0
    assert await _phones(db_session) == ["phone"]


# ---------------------------------------------------------------------------
# When a phone is forgotten
# ---------------------------------------------------------------------------


async def test_an_ended_session_ends_its_notices(db_session, relay, family):
    _, grandma, diary, _, phone = family
    await _phone(db_session, relay, grandma, "tablet")
    await db_session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == phone.session_family_id)
        .values(revoked_at=NOW)
    )
    await _publish(db_session, diary, NOW - AGO)
    await run()
    assert [p for p, _ in relay.got] == ["tablet"]
    assert await _phones(db_session) == ["tablet"]


async def test_a_session_that_only_ran_out_still_gets_them(db_session, relay, family):
    _, _, diary, _, _ = family
    await db_session.execute(update(RefreshToken).values(expires_at=NOW - timedelta(days=1)))
    await _publish(db_session, diary, NOW - AGO)
    await run()
    assert len(relay.got) == 1


async def test_nothing_shared_any_more_forgets_the_phone(db_session, relay, family):
    _, grandma, diary, permission, _ = family
    await make_diary(db_session, grandma, name="Her own")
    diary.deleted_at = NOW  # in the trash: it may come back
    await db_session.commit()
    await run()
    assert await _phones(db_session) == ["phone"]
    await db_session.delete(permission)
    await db_session.commit()
    await run()
    assert await _phones(db_session) == []


async def test_deleting_the_account_or_the_diary_takes_it_along(db_session, relay, family):
    _, grandma, _, _, _ = family
    await db_session.execute(delete(Diary).where(Diary.id == family[2].id))
    await db_session.commit()
    await run()
    assert await _phones(db_session) == []
    await _phone(db_session, relay, grandma, "again")
    # What the hard delete of an account ends with; the subscriptions go by cascade.
    await db_session.execute(delete(User).where(User.id == grandma.id))
    await db_session.commit()
    assert await _phones(db_session) == []
