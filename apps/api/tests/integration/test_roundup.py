"""Row 127: the weekly round-up email and its one-click unsubscribe."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.models import (
    DiaryPermission,
    EmailOutbox,
    EntryComment,
    NotificationPreferences,
    User,
)
from app.services.email.outbox import ROUNDUP
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)
from tests.integration.photo_helpers import register_and_login

# Saturday 19 December 2026, 17:30 UTC: 09:30 in Los Angeles (winter, UTC-8).
NOW = datetime(2026, 12, 19, 17, 30, tzinfo=UTC)
LA = "America/Los_Angeles"
UNSUBSCRIBE = "/v1/email/unsubscribe"


async def _person(db, name: str | None = None, zone: str | None = LA, **kw) -> User:
    u = await make_user(db, display_name=name, **kw)
    if zone is not None:
        db.add(NotificationPreferences(user_id=u.id, timezone=zone))
        await db.commit()
    return u


async def _share(db, diary, user, role="viewer", seen_at=None) -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role, entries_seen_at=seen_at))
    await db.commit()


async def _draft(db, diary, ago: timedelta, **fields):
    e = await make_entry(db, diary, status="draft")
    e.created_at = NOW - ago
    for k, v in fields.items():
        setattr(e, k, v)
    await db.commit()
    return e


async def _published(db, diary, ago: timedelta, photos: int = 0, **fields):
    e = await make_entry(db, diary, status="published")
    e.published_at = NOW - ago
    e.created_at = NOW - ago
    for k, v in fields.items():
        setattr(e, k, v)
    owner = await db.get(User, diary.owner_user_id)
    for _ in range(photos):
        await make_entry_photo(db, entry=e, photo=await make_photo(db, user=owner))
    await db.commit()
    return e


async def _comment(db, entry, user, ago: timedelta) -> None:
    db.add(EntryComment(entry_id=entry.id, user_id=user.id, body="Lovely", created_at=NOW - ago))
    await db.commit()


async def _lines(db, user, now=NOW) -> list[str]:
    from app.services.email.roundup import lines_for

    return [ln.text for ln in await lines_for(db, user, now)]


async def _run(db, monkeypatch, now=NOW) -> list[EmailOutbox]:
    """The beat task, with the test's session and clock. Returns every round-up row."""
    from app.workers.email_tasks import _send_roundups

    @asynccontextmanager
    async def worker_session():
        yield db
        await db.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    await _send_roundups(now)
    rows = await db.scalars(
        select(EmailOutbox)
        .where(EmailOutbox.kind == ROUNDUP)
        .order_by(EmailOutbox.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows.all())


async def test_quiet_week_sends_nothing(db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    member = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)

    assert await _run(db_session, monkeypatch) == []
    for u in (owner, member):
        await db_session.refresh(u)
        assert u.roundup_sent_at is None


async def test_keeper_drafts_made_this_week_only(db_session):
    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=8))
    await _published(db_session, diary, timedelta(days=1))
    gone = await _draft(db_session, diary, timedelta(days=1))
    gone.deleted_at = NOW
    await db_session.commit()
    assert await _lines(db_session, owner) == []

    await _draft(db_session, diary, timedelta(days=2))
    await _draft(db_session, diary, timedelta(hours=3))
    assert await _lines(db_session, owner) == ["Your diary: 2 drafts waiting."]


async def test_keeper_comments_by_others(db_session):
    owner = await _person(db_session, "Andrew")
    member = await _person(db_session, "Grandma")
    first = await make_diary(db_session, owner, name="First")
    second = await make_diary(db_session, owner, name="Second")
    await _share(db_session, first, member)
    await _share(db_session, second, member, seen_at=NOW)
    a = await _published(db_session, first, timedelta(days=20))
    b = await _published(db_session, second, timedelta(days=20))
    await _comment(db_session, a, member, timedelta(days=1))
    await _comment(db_session, b, member, timedelta(days=2))
    await _comment(db_session, b, member, timedelta(days=9))
    await _draft(db_session, second, timedelta(days=1))

    assert await _lines(db_session, owner) == [
        "Your 2 diaries: 1 draft waiting, 2 new comments."
    ]


async def test_own_actions_never_count(db_session):
    owner = await _person(db_session, "Andrew", subscription_tier="family")
    editor = await _person(db_session, "Mum")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor")
    # The owner publishes, comments, and writes a draft by hand.
    mine = await _published(
        db_session, diary, timedelta(days=1), published_by_user_id=owner.id
    )
    await _comment(db_session, mine, owner, timedelta(hours=5))
    await _draft(db_session, diary, timedelta(hours=2), created_by_user_id=owner.id)

    assert await _lines(db_session, owner) == []
    # The same things are news to the other keeper.
    assert await _lines(db_session, editor) == [
        "From Andrew: 1 draft waiting, 1 new comment."
    ]


async def test_follower_counts_only_unseen(db_session, monkeypatch):
    from app.services.feed import mark_seen

    owner = await _person(db_session, "Andrew")
    member = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    await _published(db_session, diary, timedelta(days=1), photos=3)
    await _published(db_session, diary, timedelta(days=2), photos=1)
    await _published(db_session, diary, timedelta(days=10), photos=2)  # older than a week
    await _draft(db_session, diary, timedelta(days=1))  # a draft isn't the family's news

    assert await _lines(db_session, member) == ["From Andrew: 2 new entries and 4 photos."]

    await mark_seen(db_session, member.id, up_to=NOW - timedelta(minutes=5))
    assert await _lines(db_session, member) == []
    # Only the owner (whose draft is news) gets an email.
    rows = await _run(db_session, monkeypatch)
    assert [r.user_id for r in rows] == [owner.id]


@pytest.mark.parametrize("tier", ["family", "plus", "free"])
async def test_an_editor_counts_as_what_they_can_do_now(db_session, monkeypatch, tier):
    """A stored editor whose owner's plan doesn't allow editors only views the diary (the
    owner left Family): no drafts, no comments, and the family's line instead."""
    owner = await _person(db_session, "Sam", subscription_tier=tier)
    editor = await _person(db_session, "Mum")
    viewer = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor")
    await _share(db_session, diary, viewer)
    await _draft(db_session, diary, timedelta(days=1))
    entry = await _published(db_session, diary, timedelta(days=2), photos=1)
    await _comment(db_session, entry, viewer, timedelta(hours=5))

    keeper = "1 draft waiting, 1 new comment."
    family = "1 new entry and 1 photo."
    assert await _lines(db_session, owner) == [f"Your diary: {keeper}"]
    assert await _lines(db_session, viewer) == [f"From Sam: {family}"]
    theirs = keeper if tier == "family" else family
    assert await _lines(db_session, editor) == [f"From Sam: {theirs}"]

    rows = await _run(db_session, monkeypatch)
    [mail] = [r for r in rows if r.user_id == editor.id]
    assert theirs in mail.text_body
    assert ("draft" in mail.text_body) == (tier == "family")


async def test_no_email_for_an_editor_who_only_views_and_has_seen_it_all(db_session, monkeypatch):
    owner = await _person(db_session, "Sam", subscription_tier="plus")
    editor = await _person(db_session, "Mum")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor", seen_at=NOW)
    entry = await _published(db_session, diary, timedelta(days=2))
    await _comment(db_session, entry, await _person(db_session, "Leo"), timedelta(hours=5))
    await _draft(db_session, diary, timedelta(days=1))

    assert await _lines(db_session, editor) == []
    rows = await _run(db_session, monkeypatch)
    assert [r.user_id for r in rows] == [owner.id]


async def test_keeper_and_follower_get_one_email(db_session, monkeypatch):
    me = await _person(db_session, "Andrew")
    mum = await _person(db_session, "Mum")
    mine = await make_diary(db_session, me, name="Mine")
    hers = await make_diary(db_session, mum, name="Hers")
    await _share(db_session, hers, me)
    await _draft(db_session, mine, timedelta(days=1))
    await _published(db_session, hers, timedelta(days=1))

    rows = await _run(db_session, monkeypatch)
    mine_rows = [r for r in rows if r.user_id == me.id]
    assert len(mine_rows) == 1
    text = mine_rows[0].text_body
    assert "From Mum: 1 new entry." in text
    assert "Your diary: 1 draft waiting." in text
    assert text.index("From Mum") < text.index("Your diary")
    assert mine_rows[0].subject == "This week on Perfect Day"
    assert mine_rows[0].to_address == me.email


async def test_owner_without_name_is_someone(db_session):
    owner = await _person(db_session, None)
    member = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    await _published(db_session, diary, timedelta(days=1))

    assert await _lines(db_session, member) == ["From Someone: 1 new entry."]


@pytest.mark.parametrize(
    "name",
    [
        "https://example.com/win",
        "see HTTP://evil.example",
        "www.example.com",
        "WWW.Example.com",
        "x" * 61,
    ],
)
async def test_keeper_name_that_looks_like_a_link_is_someone(db_session, name):
    """A display name is anyone's to choose; the round-up never carries a link or an essay
    in it."""
    owner = await _person(db_session, name)
    member = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    await _published(db_session, diary, timedelta(days=1))

    assert await _lines(db_session, member) == ["From Someone: 1 new entry."]


async def test_keeper_name_sixty_characters_kept(db_session):
    owner = await _person(db_session, "Grandma " + "x" * 52)
    member = await _person(db_session, "Mum")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    await _published(db_session, diary, timedelta(days=1))

    assert await _lines(db_session, member) == [f"From Grandma {'x' * 52}: 1 new entry."]


async def test_saturday_nine_to_noon_local_only(db_session):
    """R22: 09:00-11:59 local, so a beat down for a Saturday-morning deploy costs no week."""
    from app.services.email.roundup import due_user_ids

    la = await _person(db_session, "Andrew", zone=LA)
    saturday = datetime(2026, 12, 19, tzinfo=UTC)
    assert await due_user_ids(db_session, saturday.replace(hour=16, minute=5)) == []
    assert await due_user_ids(db_session, saturday.replace(hour=17, minute=5)) == [la.id]
    assert await due_user_ids(db_session, saturday.replace(hour=17, minute=59)) == [la.id]
    assert await due_user_ids(db_session, saturday.replace(hour=19, minute=5)) == [la.id]  # 11:05
    assert await due_user_ids(db_session, saturday.replace(hour=19, minute=59)) == [la.id]
    assert await due_user_ids(db_session, saturday.replace(hour=20, minute=5)) == []  # 12:05
    for other in (-1, 1):  # Friday, and Sunday: no email on a Sunday
        day = saturday + timedelta(days=other)
        assert await due_user_ids(db_session, day.replace(hour=17, minute=5)) == []


async def test_one_per_saturday_across_the_window(db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))

    assert len(await _run(db_session, monkeypatch)) == 1  # 09:30
    await _draft(db_session, diary, timedelta(hours=-1))  # more news at 10:30
    for later in (timedelta(hours=1), timedelta(hours=2), timedelta(hours=2, minutes=29)):
        assert len(await _run(db_session, monkeypatch, NOW + later)) == 1


async def test_admin_gets_no_roundup(db_session, monkeypatch):
    """Spec: the admin panel's own login is not a Perfect Day account."""
    from app.services.email.roundup import due_user_ids

    admin = await _person(db_session, "Admin")
    admin.is_admin = True
    await db_session.commit()
    diary = await make_diary(db_session, admin)
    await _draft(db_session, diary, timedelta(days=1))

    assert admin.id not in await due_user_ids(db_session, NOW)
    assert await _run(db_session, monkeypatch) == []


async def test_zone_falls_back_to_first_diary_then_los_angeles(db_session):
    from app.services.email.roundup import zone_for

    person = await _person(db_session, "Andrew", zone=None)
    assert await zone_for(db_session, person) == ZoneInfo(LA)

    other = await _person(db_session, "Mum", zone=None)
    followed = await make_diary(db_session, other, name="Hers", timezone="Europe/Paris")
    await _share(db_session, followed, person)
    assert await zone_for(db_session, person) == ZoneInfo("Europe/Paris")

    first = await make_diary(db_session, person, name="First", timezone="Asia/Tokyo")
    second = await make_diary(db_session, person, name="Second", timezone="Europe/London")
    first.created_at = NOW - timedelta(days=30)
    second.created_at = NOW - timedelta(days=60)
    await db_session.commit()
    assert await zone_for(db_session, person) == ZoneInfo("Europe/London")

    db_session.add(NotificationPreferences(user_id=person.id, timezone="Australia/Sydney"))
    await db_session.commit()
    assert await zone_for(db_session, person) == ZoneInfo("Australia/Sydney")


async def test_once_a_week(db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))

    assert len(await _run(db_session, monkeypatch)) == 1
    await db_session.refresh(owner)
    assert owner.roundup_sent_at == NOW
    assert len(await _run(db_session, monkeypatch, NOW + timedelta(minutes=20))) == 1

    next_week = NOW + timedelta(days=7)
    await _draft(db_session, diary, timedelta(days=-6))  # made during the new week
    assert len(await _run(db_session, monkeypatch, next_week)) == 2


async def test_switch_off_sends_nothing(db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    owner.notify_roundup = False
    await db_session.commit()
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))

    assert await _run(db_session, monkeypatch) == []


@pytest.mark.parametrize("state", ["pending", "blocked"])
async def test_deleted_or_blocked_get_nothing(db_session, monkeypatch, state):
    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))
    owner.deleted_at = NOW - timedelta(days=1)
    owner.hard_delete_after = NOW + timedelta(days=29) if state == "pending" else None
    await db_session.commit()

    assert await _run(db_session, monkeypatch) == []


async def test_round_up_carries_no_diary_contents(db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    member = await _person(db_session, "Grandma")
    diary = await make_diary(db_session, owner, name="Emma")
    diary.subject_name = "Emma"
    await _share(db_session, diary, member)
    await _published(
        db_session,
        diary,
        timedelta(days=1),
        photos=2,
        title="Emma's first swim",
        body_markdown="She kicked all the way across the pool.",
        location_name="Riverside Leisure Centre",
    )
    await _draft(db_session, diary, timedelta(days=1), title="Emma at the zoo")
    await _comment(
        db_session,
        await _published(db_session, diary, timedelta(days=20)),
        member,
        timedelta(days=1),
    )

    rows = await _run(db_session, monkeypatch)
    assert {r.user_id for r in rows} == {owner.id, member.id}
    for r in rows:
        blob = " ".join([r.subject, r.text_body or "", r.html_body or "", str(r.headers)])
        for secret in ("Emma", "swim", "kicked", "Riverside", "zoo", "Lovely"):
            assert secret not in blob


async def test_links_and_unsubscribe_headers(db_session, monkeypatch):
    from app.core.config import get_settings

    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))

    [row] = await _run(db_session, monkeypatch)
    web, api = get_settings().web_base_url, get_settings().api_base_url
    assert f"Open Perfect Day: {web}/\n" in row.text_body
    assert f"{web}/unsubscribe?u={owner.id}&t=" in row.text_body
    assert row.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    one_click = row.headers["List-Unsubscribe"]
    assert one_click.startswith(f"<{api}{UNSUBSCRIBE}?u={owner.id}&t=")
    assert one_click.endswith(">")
    assert str(diary.id) not in row.text_body + (row.html_body or "") + str(row.headers)


async def _one_click_path(db, monkeypatch, user) -> str:
    """The path and query of the List-Unsubscribe header of *user*'s round-up."""
    diary = await make_diary(db, user, name=f"d-{user.id.hex[:6]}")
    await _draft(db, diary, timedelta(days=1))
    rows = [r for r in await _run(db, monkeypatch) if r.user_id == user.id]
    url = urlsplit(rows[-1].headers["List-Unsubscribe"].strip("<>"))
    return f"{url.path}?{url.query}"


async def test_unsubscribe_one_click_turns_off(client, db_session, monkeypatch):
    owner = await _person(db_session, "Andrew")
    path = await _one_click_path(db_session, monkeypatch, owner)

    r = await client.post(
        path,
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 200
    await db_session.refresh(owner)
    assert owner.notify_roundup is False
    # A second click (or the mail app retrying) is fine too.
    assert (await client.post(path)).status_code == 200

    # Next Saturday: nothing, though there is news.
    await _draft(db_session, (await make_diary(db_session, owner, name="Again")), timedelta(0))
    assert len(await _run(db_session, monkeypatch, NOW + timedelta(days=7))) == 1


async def test_unsubscribe_bad_token_400(client, db_session):
    from app.services.email.roundup import unsubscribe_token

    owner = await _person(db_session, "Andrew")
    other = await _person(db_session, "Mum")
    good = unsubscribe_token(owner.id)
    bad = [
        {"u": str(owner.id), "t": unsubscribe_token(other.id)},
        {"u": str(owner.id), "t": good[:-1] + ("A" if good[-1] != "A" else "B")},
        {"u": str(owner.id), "t": "é" * 43},
        {"u": str(owner.id), "t": ""},
        {"u": "not-a-uuid", "t": good},
        {"u": str(owner.id)},
        {},
    ]
    for params in bad:
        r = await client.post(UNSUBSCRIBE, params=params)
        assert r.status_code == 400, params
        assert r.json()["detail"]["code"] == "token_invalid"
    await db_session.refresh(owner)
    assert owner.notify_roundup is True


async def test_unsubscribe_then_profile_on_again(client, db_session, monkeypatch):
    from app.services.email.roundup import unsubscribe_token

    headers = await register_and_login(client, "roundup-again@example.com")
    user = (
        await db_session.scalars(select(User).where(User.email == "roundup-again@example.com"))
    ).one()
    prefs = await db_session.get(NotificationPreferences, user.id)
    if prefs is None:
        db_session.add(NotificationPreferences(user_id=user.id, timezone=LA))
    else:
        prefs.timezone = LA
    await db_session.commit()

    r = await client.post(UNSUBSCRIBE, params={"u": str(user.id), "t": unsubscribe_token(user.id)})
    assert r.status_code == 200
    me = await client.get("/v1/auth/me", headers=headers)
    assert me.json()["notify_roundup"] is False

    diary = await make_diary(db_session, user)
    await _draft(db_session, diary, timedelta(days=1))
    assert await _run(db_session, monkeypatch) == []

    r = await client.patch("/v1/auth/me", json={"notify_roundup": True}, headers=headers)
    assert r.status_code == 200
    rows = await _run(db_session, monkeypatch, NOW + timedelta(minutes=10))
    assert [r.user_id for r in rows] == [user.id]


# ---------------------------------------------------------------------------
# Re-checked at send (final review, item 1)
# ---------------------------------------------------------------------------


class _Sender:
    def __init__(self) -> None:
        self.calls: list = []

    async def send(self, msg) -> str:
        self.calls.append(msg)
        return "prov-1"


@pytest.mark.parametrize("change", ["unsubscribed", "pending", "blocked"])
async def test_held_roundup_skipped_if_off_or_leaving(db_session, monkeypatch, change):
    """A round-up queued, then held (cap, no key), is checked again when it goes."""
    from app.services.email.outbox import send_one

    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))
    [row] = await _run(db_session, monkeypatch)
    row_id = row.id
    if change == "unsubscribed":
        owner.notify_roundup = False
    else:
        owner.deleted_at = NOW
        owner.hard_delete_after = NOW + timedelta(days=30) if change == "pending" else None
    await db_session.commit()
    sender = _Sender()

    # Its next_attempt_at is the database's clock at queueing.
    await send_one(db_session, row_id, sender, datetime.now(UTC) + timedelta(minutes=1))

    assert sender.calls == []
    row = await db_session.scalar(
        select(EmailOutbox)
        .where(EmailOutbox.id == row_id)
        .execution_options(populate_existing=True)
    )
    assert (row.status, row.sent_at, row.provider_id) == ("skipped", None, None)
    # Never sent, so nothing to keep.
    assert (row.text_body, row.html_body) == (None, None)


async def test_held_roundup_still_on_is_sent(db_session, monkeypatch):
    from app.services.email.outbox import send_one

    owner = await _person(db_session, "Andrew")
    diary = await make_diary(db_session, owner)
    await _draft(db_session, diary, timedelta(days=1))
    [row] = await _run(db_session, monkeypatch)
    row_id = row.id
    sender = _Sender()

    await send_one(db_session, row_id, sender, datetime.now(UTC) + timedelta(minutes=1))

    assert len(sender.calls) == 1


async def test_unsubscribe_get_redirects_to_the_page_and_changes_nothing(client, db_session):
    """A mail app or a person opening the List-Unsubscribe URL in a browser (final review
    item 6): the web page asks first, so a link scanner's GET turns nothing off."""
    from urllib.parse import parse_qs

    from app.core.config import get_settings
    from app.services.email.roundup import unsubscribe_token

    owner = await _person(db_session, "Andrew")
    token = unsubscribe_token(owner.id)

    r = await client.get(UNSUBSCRIBE, params={"u": str(owner.id), "t": token})

    assert r.status_code == 303
    target = urlsplit(r.headers["location"])
    web = urlsplit(get_settings().web_base_url)
    assert (target.scheme, target.netloc, target.path) == (web.scheme, web.netloc, "/unsubscribe")
    assert parse_qs(target.query) == {"u": [str(owner.id)], "t": [token]}
    await db_session.refresh(owner)
    assert owner.notify_roundup is True


async def test_unsubscribe_get_with_nothing_still_redirects(client):
    r = await client.get(UNSUBSCRIBE)
    assert r.status_code == 303
    assert urlsplit(r.headers["location"]).path == "/unsubscribe"
